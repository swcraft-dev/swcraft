"""Data types across the exchange: native declarations, earlier files, mapping sets, stubs (``dependencies.py``)."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, get_args

import pytest
import yaml
from component_import_support import (
    export_target,
    physical_source_model,
    type_layer_elements,
    write_source_yaml,
)
from enum_category_support import rewrite_enum_type_category
from external_stubs_support import interface_stub, type_stub
from fixed_uuids import without_uuids
from lxml import etree
from model_files import model_element_path, write_model_element
from project_support import files_of, init_project
from repo_paths import REPO_ROOT
from swcraft_tools.arxml_import import ExportDecisions, map_data_types, map_interfaces
from swcraft_tools.arxml_reader import read_arxml
from swcraft_tools.capability_markers import ACCESS_POINTS, DATA_TYPES
from swcraft_tools.cli import main
from swcraft_tools.component_exchange import (
    ClosureValidationError,
    ComponentExchangeError,
    ComponentImportConflictError,
    ComponentImportReport,
    LossyComponentImportError,
    export_all_components,
    export_component,
    import_component,
    plan_component_import,
)
from swcraft_tools.reader import read_interfaces, read_swc_model
from swcraft_tools.schema import (
    DataType,
    EnumDataType,
    ReferenceDataType,
)
from swcraft_tools.validator import (
    check_cross_layer_consistency,
    check_duplicate_uuids,
)
from swcraft_tools.writer import generate_arxml

NS = "{http://autosar.org/schema/r4.0}"

#: Every data type class, the members of the discriminated union.
DATA_TYPE_CLASSES: tuple[type, ...] = get_args(get_args(DataType)[0])


def _with_mapping_set(text: str, pairs: list[tuple[str, str]]) -> str:
    """Return *text* with one ``DATA-TYPE-MAPPING-SET`` appended to the last ``ELEMENTS`` of ``/DataTypes``.

    A component export carries no mapping set, so a test that needs one injects it; the
    set goes into the last layer package so the references still point backwards.

    Args:
        text: a whole ARXML document.
        pairs: ``(application path, implementation path)`` per map, each below
            ``/DataTypes`` (``Application/Gear_T``).
    """
    marker = text.index("<SHORT-NAME>PortInterfaces</SHORT-NAME>")
    close = text.rindex("</ELEMENTS>", 0, marker)
    maps = "".join(
        "            <DATA-TYPE-MAP>\n"
        '              <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">'
        f"/DataTypes/{application}</APPLICATION-DATA-TYPE-REF>\n"
        '              <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">'
        f"/DataTypes/{implementation}</IMPLEMENTATION-DATA-TYPE-REF>\n"
        "            </DATA-TYPE-MAP>\n"
        for application, implementation in pairs
    )
    block = (
        "        <DATA-TYPE-MAPPING-SET>\n"
        "          <SHORT-NAME>DataTypeMappingSet</SHORT-NAME>\n"
        "          <DATA-TYPE-MAPS>\n" + maps + "          </DATA-TYPE-MAPS>\n"
        "        </DATA-TYPE-MAPPING-SET>\n"
    )
    return text[:close] + block + text[close:]


class TestAForeignApplicationEnumNamedLikeTheRetiredViewImportsWhole:
    """A TEXTTABLE enum named ``{B}_AppView`` keeps its literals.

    Such a foreign, XSD-valid file imports as the enum, never as a plain type over ``B`` with its
    literals silently dropped; asserted end to end through the written model.
    """

    #: The suffix of an input written by ``0.12.0`` or earlier; nothing this tree writes carries it.
    _APP_VIEW_SUFFIX = "_AppView"

    _ENUM = f"Gear_T{_APP_VIEW_SUFFIX}"

    @classmethod
    def _foreign_export(cls, tmp_path: Path) -> Path:
        """TargetSwc's export with its enum renamed to ``{B}_AppView`` and paired: a file the writer never emits."""
        _, arxml = export_target(tmp_path)
        text = arxml.read_text(encoding="utf-8")
        text = text.replace("<SHORT-NAME>Gear_T</SHORT-NAME>", f"<SHORT-NAME>{cls._ENUM}</SHORT-NAME>")
        text = text.replace("/DataTypes/Application/Gear_T<", f"/DataTypes/Application/{cls._ENUM}<")
        text = text.replace(
            "        <APPLICATION-ARRAY-DATA-TYPE>",
            "        <IMPLEMENTATION-DATA-TYPE>\n"
            "          <SHORT-NAME>Gear_T</SHORT-NAME>\n"
            "          <CATEGORY>VALUE</CATEGORY>\n"
            "          <SW-DATA-DEF-PROPS>\n"
            "            <SW-DATA-DEF-PROPS-VARIANTS>\n"
            "              <SW-DATA-DEF-PROPS-CONDITIONAL>\n"
            '                <BASE-TYPE-REF DEST="SW-BASE-TYPE">/DataTypes/Base/uint8_base</BASE-TYPE-REF>\n'
            "                <SW-CALIBRATION-ACCESS>NOT-ACCESSIBLE</SW-CALIBRATION-ACCESS>\n"
            "              </SW-DATA-DEF-PROPS-CONDITIONAL>\n"
            "            </SW-DATA-DEF-PROPS-VARIANTS>\n"
            "          </SW-DATA-DEF-PROPS>\n"
            "        </IMPLEMENTATION-DATA-TYPE>\n"
            "        <APPLICATION-ARRAY-DATA-TYPE>",
            1,
        )
        # The inserted implementation type lands in the application layer's package, beside the array.
        text = _with_mapping_set(text, [(f"Application/{cls._ENUM}", "Application/Gear_T")])
        foreign = tmp_path / "foreign-enum.arxml"
        foreign.write_text(text, encoding="utf-8")
        return foreign

    def test_the_enum_is_mapped_with_its_literals(self, tmp_path: Path) -> None:
        """The mapper keeps the enum; its literals are the entries of the ``texttable`` it names."""
        model = read_arxml(str(self._foreign_export(tmp_path)))

        forms: list = []
        data_types, _registry, _skips = map_data_types(model, elements=forms)

        survivor = {d.name: d for d in data_types}.get(self._ENUM)
        assert isinstance(survivor, EnumDataType), f"the enum was collapsed away: {sorted(d.name for d in data_types)}"
        (table,) = [form for form in forms if form.name == survivor.compu_method_ref]
        assert [entry.name for entry in table.entries] == ["PARK", "DRIVE"]

    def test_the_import_writes_the_enum_and_the_pair_that_named_it(self, tmp_path: Path) -> None:
        """End to end: the enum, the implementation type beside it and the set that pairs them.

        The file renames the enum and not its computation method, so ``Gear_T_CompuMethod``
        is not the enum's private form and arrives as a ``texttable`` element the enum names.
        """
        foreign = self._foreign_export(tmp_path)
        project = init_project(tmp_path / "proj")

        report = import_component(str(foreign), str(project / "model"))

        assert self._ENUM in report.created_data_types
        written = yaml.safe_load(
            (model_element_path(project / "model", self._ENUM, kind="enum")).read_text(encoding="utf-8")
        )
        assert written["kind"] == "enum"
        assert written["compu_method_ref"] == "Gear_T_CompuMethod"
        table = yaml.safe_load(
            model_element_path(project / "model", "Gear_T_CompuMethod", layer="compu_methods").read_text(
                encoding="utf-8"
            )
        )
        assert [entry["name"] for entry in table["entries"]] == ["PARK", "DRIVE"]
        assert report.created_elements == {"compu_methods": ["Gear_T_CompuMethod"]}
        assert report.created_mapping_sets == ["DataTypeMappingSet"]


class TestAnUpdateWhoseClosureCarriesAReferenceType:
    """``import component --update`` writes a reference type through ``element_to_dict``.

    A created type is dumped through ``element_to_dict`` when the update's writes are settled
    (``component_exchange/import_.py::_settle_uuids``), the one production path that reaches the serializer
    for a data type inside an update; the export
    hands it a ``ReferenceDataType`` written as ``TYPE_REFERENCE``, and the import hands one back. A
    created type is the only data type the update serializes (an existing one is reused or refused), so
    the file-level check covers every call.
    """

    @staticmethod
    def _source(tmp_path: Path) -> str:
        root = tmp_path / "reference_source"
        types = root / "data_types"
        write_source_yaml(
            model_element_path(root, "float32_base", kind="base_type"),
            {
                "name": "float32_base",
                "kind": "base_type",
                "size": 32,
                "encoding": "IEEE754",
                "native_declaration": "float32",
            },
        )
        write_source_yaml(types / "float32.yaml", {"name": "float32", "kind": "value_type", "base": "float32_base"})
        write_source_yaml(types / "SpeedRef.yaml", {"name": "SpeedRef", "kind": "reference_type", "base": "float32"})
        write_source_yaml(
            root / "interfaces" / "ISpeed.yaml",
            {
                "name": "ISpeed",
                "kind": "sender_receiver",
                "data_elements": [
                    {"name": "raw", "implementation_type": "float32"},
                    {"name": "speed", "implementation_type": "SpeedRef"},
                ],
            },
        )
        write_source_yaml(
            root / "swc" / "body" / "TargetSwc.yaml",
            {
                "name": "TargetSwc",
                "type": "application",
                "ports": [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}],
                "handle_termination_and_restart": "no_support",
            },
        )
        return str(root)

    def test_the_update_writes_every_created_type_as_its_serializer_payload(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from swcraft_tools.component_exchange import export as export_module
        from swcraft_tools.component_exchange import import_ as import_module

        reached: dict[str, list[tuple[str, Any, dict[str, Any]]]] = {"export": [], "import": []}

        def spy(side: str, real: Any) -> Any:
            def serialize(element: Any) -> dict[str, Any]:
                payload = real(element)
                if isinstance(element, DATA_TYPE_CLASSES):
                    reached[side].append((type(element).__name__, element, payload))
                return payload

            return serialize

        monkeypatch.setattr(export_module, "element_to_dict", spy("export", export_module.element_to_dict))
        monkeypatch.setattr(import_module, "element_to_dict", spy("import", import_module.element_to_dict))

        arxml = tmp_path / "TargetSwc.arxml"
        export_component(self._source(tmp_path), "TargetSwc", str(arxml))

        assert "ReferenceDataType" in {name for name, _, _ in reached["export"]}
        assert "<CATEGORY>TYPE_REFERENCE</CATEGORY>" in arxml.read_text(encoding="utf-8")

        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        write_source_yaml(model_root / "swc" / "body" / "TargetSwc.yaml", {"name": "TargetSwc", "type": "application"})

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.swc_action == "updated"
        written = {dt.name: dt for dt in type_layer_elements(str(model_root))}
        assert sorted(written) == ["SpeedRef", "float32", "float32_base"]
        assert sorted(element.name for _, element, _ in reached["import"]) == sorted(written)
        for _, element, payload in reached["import"]:
            assert written[element.name] == element
            on_disk = yaml.safe_load(
                model_element_path(model_root, element.name, kind=element.kind).read_text(encoding="utf-8")
            )
            assert on_disk == payload
        # The reference type arrives one step and the update serializes it.
        assert {name for name, _, _ in reached["import"]} == {"BaseDataType", "ValueDataType", "ReferenceDataType"}
        assert without_uuids(written["SpeedRef"]) == ReferenceDataType(
            name="SpeedRef", kind="reference_type", base="float32"
        )


# What a declared type reads back as, through the exchange


def _data_type_source(tmp_path: Path, data_types: list[dict[str, Any]], elements: list[dict[str, Any]]) -> str:
    """A one-component source model: *data_types*, one interface ``IRaw`` over *elements*, one SWC."""
    root = tmp_path / "data_type_source"
    for data_type in data_types:
        write_source_yaml(model_element_path(root, data_type["name"], kind=data_type["kind"]), data_type)
    write_source_yaml(
        root / "interfaces" / "IRaw.yaml",
        {"name": "IRaw", "kind": "sender_receiver", "data_elements": elements},
    )
    write_source_yaml(
        root / "swc" / "body" / "TargetSwc.yaml",
        {
            "name": "TargetSwc",
            "type": "application",
            "ports": [{"name": "pRaw", "direction": "provide", "interface": "IRaw"}],
            "handle_termination_and_restart": "no_support",
        },
    )
    return str(root)


def _exchange(tmp_path: Path, source_root: str) -> tuple[Path, ComponentImportReport]:
    """Export ``TargetSwc`` from *source_root* and import it into a fresh project."""
    arxml = tmp_path / "TargetSwc.arxml"
    export_component(source_root, "TargetSwc", str(arxml))
    project = init_project(tmp_path / "proj")
    return project / "model", import_component(str(arxml), str(project / "model"))


class TestADeclaredBaseTypeAndImplementationTypeImportUnchanged:
    """A declared base type and a declared implementation type are never collapsed.

    A value type ``uint8_impl`` over a base type ``uint8`` is a declared pair; collapsing it
    would delete a declared type and re-type the data element by a base type, which no
    AUTOSAR release admits. The file carries the data-types marker, which is what lets the
    pair through; an unmarked earlier-release file is refused
    (``TestAComponentFileAnEarlierReleaseWroteIsRefusedByItsTwin``).
    """

    _TYPES: list[dict[str, Any]] = [
        {"name": "uint8", "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8_t"},
        {"name": "uint8_impl", "kind": "value_type", "base": "uint8"},
    ]

    def test_both_types_and_the_reference_to_the_implementation_type_round_trip(self, tmp_path: Path) -> None:
        source_root = _data_type_source(tmp_path, self._TYPES, [{"name": "raw", "implementation_type": "uint8_impl"}])

        model_root, report = _exchange(tmp_path, source_root)

        exported = (tmp_path / "TargetSwc.arxml").read_text(encoding="utf-8")
        assert f'<SD GID="{DATA_TYPES.sd_gid}">' in exported, "the file under test carries the marker"
        assert report.created_data_types == ["uint8", "uint8_impl"]
        assert {d.name: without_uuids(d) for d in type_layer_elements(str(model_root))} == {
            d.name: d for d in type_layer_elements(source_root)
        }
        (iface,) = read_interfaces(str(model_root))
        assert [(de.name, de.implementation_type) for de in iface.data_elements] == [("raw", "uint8_impl")]

    def test_the_mapper_keeps_the_pair(self, tmp_path: Path) -> None:
        """The two kinds and the reference between them, straight off ``map_data_types``."""
        source_root = _data_type_source(tmp_path, self._TYPES, [{"name": "raw", "implementation_type": "uint8_impl"}])
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        model = read_arxml(str(arxml))

        forms: list = []
        data_types, registry, _skips = map_data_types(model, elements=forms)
        interfaces, _ = map_interfaces(ExportDecisions(model), registry, data_types, elements=forms)

        assert [d.name for d in data_types] == ["uint8", "uint8_impl"]
        assert interfaces[0].data_elements[0].implementation_type == "uint8_impl"


class TestAnImplementationTypeReadsBackAsTheKindItsCategoryDeclares:
    """An implementation type reads back as the kind its ``CATEGORY`` declares.

    ``VALUE`` reads back as a ``value_type`` over the base type its ``BASE-TYPE-REF`` names,
    ``TYPE_REFERENCE`` as a ``reference_type`` over the implementation type its
    ``IMPLEMENTATION-DATA-TYPE-REF`` names: one link each, however long the chain.
    """

    _TYPES: list[dict[str, Any]] = [
        {"name": "raw_base", "kind": "base_type", "size": 16, "encoding": "NONE", "native_declaration": "uint16_t"},
        {"name": "Raw", "kind": "value_type", "base": "raw_base"},
        {"name": "RawRef", "kind": "reference_type", "base": "Raw"},
        {"name": "RawRefRef", "kind": "reference_type", "base": "RawRef"},
    ]

    def test_every_link_reads_back_as_the_kind_it_was_declared(self, tmp_path: Path) -> None:
        """Every link named by a data element of its own, so no closure walk is needed to reach it."""
        source_root = _data_type_source(
            tmp_path,
            self._TYPES,
            [
                {"name": "a", "implementation_type": "Raw"},
                {"name": "b", "implementation_type": "RawRef"},
                {"name": "c", "implementation_type": "RawRefRef"},
            ],
        )

        model_root, _report = _exchange(tmp_path, source_root)

        written = {d.name: without_uuids(d) for d in type_layer_elements(str(model_root))}
        assert written == {d.name: d for d in type_layer_elements(source_root)}
        assert {name: type(d).__name__ for name, d in written.items()} == {
            "raw_base": "BaseDataType",
            "Raw": "ValueDataType",
            "RawRef": "ReferenceDataType",
            "RawRefRef": "ReferenceDataType",
        }

    def test_a_chain_named_only_by_its_top_link_round_trips_whole(self, tmp_path: Path) -> None:
        """The same chain through the closure: only ``RawRefRef`` is named, and every link below it arrives."""
        source_root = _data_type_source(tmp_path, self._TYPES, [{"name": "c", "implementation_type": "RawRefRef"}])

        model_root, report = _exchange(tmp_path, source_root)

        assert report.created_data_types == [
            "raw_base",
            "Raw",
            "RawRef",
            "RawRefRef",
        ]  # the export's source-path order: Application, Base, Implementation
        assert {d.name: without_uuids(d) for d in type_layer_elements(str(model_root))} == {
            d.name: d for d in type_layer_elements(source_root)
        }


#: The ``uint8`` / ``uint8`` shape: a base type whose declared native declaration IS its own name.
_NAME_EQUAL_TYPES: list[dict[str, Any]] = [
    {"name": "uint8", "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8"},
    {"name": "UInt8_T", "kind": "value_type", "base": "uint8"},
]


class TestANativeDeclarationEqualToTheTypeNameSurvivesTheExchange:
    """A ``native_declaration`` equal to its base type's name is a declaration like any other.

    ``import component`` does not reset it to empty on the written element or in the comparison, which would drop a
    real declaration and leave a ``check-model`` finding the architect never caused.
    """

    def test_the_key_survives_export_then_import(self, tmp_path: Path) -> None:
        source_root = _data_type_source(
            tmp_path, _NAME_EQUAL_TYPES, [{"name": "raw", "implementation_type": "UInt8_T"}]
        )

        model_root, report = _exchange(tmp_path, source_root)

        on_disk = yaml.safe_load(
            (model_element_path(model_root, "uint8", kind="base_type")).read_text(encoding="utf-8")
        )
        assert on_disk.get("native_declaration") == "uint8", on_disk
        assert {d.name: without_uuids(d) for d in type_layer_elements(str(model_root))} == {
            d.name: d for d in type_layer_elements(source_root)
        }
        assert report.native_declaration_missing_lines == []
        assert "Base types written without a native declaration" not in report.render()
        assert not [
            record
            for record in check_cross_layer_consistency(model_root=str(model_root)).records
            if record.rule == "data-type.base-type-native-declaration-missing"
        ]

    def test_a_reimport_into_the_source_project_is_a_no_op(self, tmp_path: Path) -> None:
        source_root = _data_type_source(
            tmp_path, _NAME_EQUAL_TYPES, [{"name": "raw", "implementation_type": "UInt8_T"}]
        )
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        before = files_of(Path(source_root))

        report = import_component(str(arxml), source_root)

        assert (report.swc_action, report.reused_data_types, report.written_paths) == (
            "unchanged",
            ["uint8", "UInt8_T"],  # the export's source-path order: Application, Base, Implementation
            [],
        )
        assert files_of(Path(source_root)) == before

    def test_a_target_declaring_none_is_a_divergence_and_not_a_silent_reuse(self, tmp_path: Path) -> None:
        """A target declaring no native declaration, against an export declaring ``uint8``, is a conflict.

        Neither side is reset to empty, which would compare them equal: a silent reuse.
        """
        source_root = _data_type_source(
            tmp_path, _NAME_EQUAL_TYPES, [{"name": "raw", "implementation_type": "UInt8_T"}]
        )
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        write_model_element(model_root, {"name": "uint8", "kind": "base_type", "size": 8, "encoding": "NONE"})
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError, match="uint8") as exc_info:
            import_component(str(arxml), str(model_root))

        assert any("'uint8'" in entry for entry in exc_info.value.conflicts), exc_info.value.conflicts
        assert files_of(model_root) == before


class TestAForeignComponentWithoutANativeDeclarationIsListedWrittenAndReported:
    """A foreign component whose ``SW-BASE-TYPE`` carries no ``NATIVE-DECLARATION``, imported.

    Valid AUTOSAR (``minOccurs="0"`` at 4.2.2 and 4.3.0) and never written by SWCraft. The
    base type is written without the key and listed under ``import model``'s heading,
    nothing skipped, and ``check-model`` reports it until one is declared.
    """

    HEADING = "Base types written without a native declaration (check-model reports each)"

    @staticmethod
    def _foreign_export(tmp_path: Path) -> Path:
        source_root = _data_type_source(
            tmp_path, _NAME_EQUAL_TYPES, [{"name": "raw", "implementation_type": "UInt8_T"}]
        )
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        text, removed = re.subn(
            r"\n\s*<NATIVE-DECLARATION>uint8</NATIVE-DECLARATION>", "", arxml.read_text(encoding="utf-8")
        )
        assert removed == 1, "precondition: the export declares exactly one native declaration"
        foreign = tmp_path / "foreign-no-native-declaration.arxml"
        foreign.write_text(text, encoding="utf-8")
        return foreign

    def test_the_report_lists_it_with_its_source_path_and_skips_nothing(self, tmp_path: Path) -> None:
        from swcraft_tools.arxml_import.report import NATIVE_DECLARATION_MISSING_HEADING

        foreign = self._foreign_export(tmp_path)
        project = init_project(tmp_path / "proj")

        report = import_component(str(foreign), str(project / "model"))

        assert NATIVE_DECLARATION_MISSING_HEADING == self.HEADING
        assert report.native_declaration_missing_lines == ["uint8 (/DataTypes/Base/uint8)"]
        rendered = report.render()
        assert rendered.count(f"{self.HEADING}:") == 1, rendered
        section = rendered.split(f"{self.HEADING}:", 1)[1].splitlines()[1:2]
        assert section == ["  - uint8 (/DataTypes/Base/uint8)"], rendered
        assert not [line for line in report.skip_lines if "uint8" in line], report.skip_lines
        assert report.created_data_types == [
            "uint8",
            "UInt8_T",
        ]  # the export's source-path order: Application, Base, Implementation

    def test_the_plan_the_mcp_tool_renders_and_a_dry_run_list_it_too(self, tmp_path: Path) -> None:
        foreign = self._foreign_export(tmp_path)
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")

        plan = plan_component_import(str(foreign), str(project / "model"), dry_run=True)
        dry = import_component(str(foreign), str(project / "model"), dry_run=True)

        assert plan.report.native_declaration_missing_lines == ["uint8 (/DataTypes/Base/uint8)"]
        assert dry.native_declaration_missing_lines == ["uint8 (/DataTypes/Base/uint8)"]
        assert f"{self.HEADING}:" in plan.report.render()
        assert files_of(project / "model") == before

    def test_the_written_file_carries_no_native_declaration_key(self, tmp_path: Path) -> None:
        foreign = self._foreign_export(tmp_path)
        project = init_project(tmp_path / "proj")

        import_component(str(foreign), str(project / "model"))

        on_disk = yaml.safe_load(
            (model_element_path(project / "model", "uint8", kind="base_type")).read_text(encoding="utf-8")
        )
        assert "native_declaration" not in on_disk, on_disk

    def test_check_model_reports_the_rule_and_generation_refuses(self, tmp_path: Path) -> None:
        foreign = self._foreign_export(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"

        import_component(str(foreign), str(model_root))

        # A fresh project links no requirement, so the component's own finding is
        # beside it; the data-type findings are the whole of what this asserts.
        records = check_cross_layer_consistency(model_root=str(model_root)).records
        assert [
            (record.rule, record.subjects[0].element) for record in records if record.rule.startswith("data-type.")
        ] == [("data-type.base-type-native-declaration-missing", "uint8")], records
        output = tmp_path / "out.arxml"
        with pytest.raises(ValueError, match=r"Base type\(s\) \['uint8'\]"):
            generate_arxml(str(model_root), str(output))
        assert not output.exists()

    def test_a_base_type_the_target_already_holds_is_reused_and_not_listed(self, tmp_path: Path) -> None:
        """Only a WRITTEN base type is listed: a reused one writes nothing, and its finding predates the import."""
        foreign = self._foreign_export(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        write_model_element(model_root, {"name": "uint8", "kind": "base_type", "size": 8, "encoding": "NONE"})

        report = import_component(str(foreign), str(model_root))

        assert report.reused_data_types == ["uint8"]
        assert report.native_declaration_missing_lines == []
        assert self.HEADING not in report.render()


class TestAComponentFileAnEarlierReleaseWroteIsRefusedByItsTwin:
    """An earlier writer's ``{B}_impl`` twin over every primitive ``B``: its unmarked file is refused.

    Three hand-trimmed fixtures in that writer's shape: ``ExampleSWC.arxml`` (an interface
    typed by the twin ``float32_impl``), ``TwinBesideAValueType.arxml`` (the twin beside a
    value type, referenced by nothing) and ``TwinBehindARecordView.arxml`` (a record field
    typed by ``float32_AppView``, mapped onto the twin). Nothing is converted: the file is
    re-exported with this release.

    The exporter's word decides, not the bytes: the refusal fires only where the behaviour
    carries no ``SD GID="DATA-TYPES"``, since a model of this release declaring a value type
    ``{B}_impl`` over a base type ``B`` exports the same shape. Does not reach: a file from
    another tool declaring such a twin without a SWCraft marker is refused with the same
    sentence; a hand-written marker is believed; a twin over a base type the file does not
    declare passes to the ordinary import.
    """

    FIXTURES = REPO_ROOT / "packages" / "tools" / "tests" / "fixtures" / "component_exchange" / "earlier_release"
    SOURCE = FIXTURES / "ExampleSWC.arxml"
    #: The two shapes the earlier writer reached its twin by other than typing a prototype by it.
    INDIRECT = ("TwinBesideAValueType.arxml", "TwinBehindARecordView.arxml")
    SENTENCE = (
        "this component file was written by an earlier SWCraft release (it carries the `float32_impl` "
        "implementation-type twin that release invented and no data-types marker); re-export it with this release"
    )

    @pytest.mark.parametrize("fixture", ("ExampleSWC.arxml", *INDIRECT))
    def test_the_fixture_is_not_git_ignored(self, fixture: str) -> None:
        """The fixture is not git-ignored: ``.gitignore`` ignores ``*.arxml``, negations non-recursive.

        Without the negation ``git add`` skips the fixture silently and every test here runs
        against a local copy a fresh clone lacks.
        """
        path = (self.FIXTURES / fixture).relative_to(REPO_ROOT)
        # --no-index so the answer comes from the ignore rules alone, and no --verbose
        # so the exit code stays the verdict (a matched negation makes --verbose exit 0).
        completed = subprocess.run(
            ["git", "check-ignore", "--no-index", path.as_posix()],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert completed.returncode != 0, f"{path} is git-ignored — add a negation to .gitignore"

    @staticmethod
    def _copy_of_examples_basic(tmp_path: Path) -> Path:
        project = tmp_path / "basic"
        shutil.copytree(REPO_ROOT / "examples" / "basic" / "model", project / "model")
        shutil.copyfile(REPO_ROOT / "examples" / "basic" / "swcraft.yaml", project / "swcraft.yaml")
        return project

    def test_a_fresh_project_refuses_it_and_writes_nothing(self, tmp_path: Path) -> None:
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")

        with pytest.raises(ComponentExchangeError) as refused:
            import_component(str(self.SOURCE), str(project / "model"))

        assert str(refused.value) == self.SENTENCE
        assert type(refused.value).__name__ == "EarlierReleaseExportError"
        assert files_of(project / "model") == before

    def test_an_upgraded_project_holding_the_component_is_told_to_re_export_not_that_it_diverges(
        self, tmp_path: Path
    ) -> None:
        project = self._copy_of_examples_basic(tmp_path)

        with pytest.raises(ComponentExchangeError) as refused:
            plan_component_import(str(self.SOURCE), str(project / "model"), update=True, dry_run=True)

        assert str(refused.value) == self.SENTENCE

    def test_the_cli_prints_the_sentence_with_no_path_and_exits_one(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        project = init_project(tmp_path / "proj")
        manifest = str(project / "swcraft.yaml")
        argv = ["swcraft", "import", "component", "--source", str(self.SOURCE), "--project", manifest]
        monkeypatch.setattr("sys.argv", [*argv, "--dry-run"])

        with pytest.raises(SystemExit) as exited:
            main()

        assert exited.value.code == 1
        err = capsys.readouterr().err
        assert f"Error: {self.SENTENCE}\n" in err, err
        assert str(tmp_path) not in err

    def test_an_export_of_this_release_is_not_mistaken_for_one(self, tmp_path: Path) -> None:
        """``examples/basic`` exported now declares ``float32_base`` and ``float32``: no twin, and it imports."""
        exported = tmp_path / "ExampleSWC.arxml"
        export_component(str(REPO_ROOT / "examples" / "basic" / "model"), "ExampleSWC", str(exported))
        project = init_project(tmp_path / "proj")

        report = import_component(str(exported), str(project / "model"), dry_run=True)

        assert report.swc == "ExampleSWC"

    @pytest.mark.parametrize("fixture", INDIRECT)
    def test_a_twin_no_prototype_is_typed_by_is_refused_too(self, fixture: str, tmp_path: Path) -> None:
        """Whatever reaches the twin is refused, not only a prototype typed by it.

        Neither file imports ``float32_impl`` (or ``float32_AppView`` from the record).
        """
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")

        with pytest.raises(ComponentExchangeError) as refused:
            import_component(str(self.FIXTURES / fixture), str(project / "model"))

        assert str(refused.value) == self.SENTENCE
        assert type(refused.value).__name__ == "EarlierReleaseExportError"
        assert files_of(project / "model") == before

    @pytest.mark.parametrize("fixture", INDIRECT)
    def test_an_upgraded_project_is_told_to_re_export_for_either_indirect_shape(
        self, fixture: str, tmp_path: Path
    ) -> None:
        project = self._copy_of_examples_basic(tmp_path)

        with pytest.raises(ComponentExchangeError) as refused:
            plan_component_import(str(self.FIXTURES / fixture), str(project / "model"), update=True, dry_run=True)

        assert str(refused.value) == self.SENTENCE

    def test_a_record_over_a_twin_through_a_view_named_for_the_base_is_decided_by_the_marker(
        self, tmp_path: Path
    ) -> None:
        """On the record-through-view shape the data-types marker is the whole discriminator.

        The record field is typed by ``float32_AppView``, which the mapping set maps onto the
        twin ``float32_impl``, so the twin is reached only through the view and the set. Unmarked, the
        fixture is refused with the re-export sentence; with the data-types marker the same bytes import.
        """
        fixture = self.FIXTURES / "TwinBehindARecordView.arxml"
        anchor = "<SHORT-NAME>ExampleSWC_InternalBehavior</SHORT-NAME>"
        text = fixture.read_text(encoding="utf-8")
        marked = tmp_path / "Marked.arxml"
        marked.write_text(
            text.replace(
                anchor,
                anchor + f'<ADMIN-DATA><SDGS><SDG GID="SWCRAFT"><SD GID="{DATA_TYPES.sd_gid}">'
                "any text</SD></SDG></SDGS></ADMIN-DATA>",
            ),
            encoding="utf-8",
            newline="\n",
        )
        project = init_project(tmp_path / "proj")

        assert import_component(str(marked), str(project / "model"), dry_run=True).swc == "ExampleSWC"
        with pytest.raises(ComponentExchangeError) as refused:
            import_component(str(fixture), str(project / "model"), dry_run=True)

        assert str(refused.value) == self.SENTENCE

    def test_an_access_points_marker_alone_does_not_answer_it(self, tmp_path: Path) -> None:
        """The releases that wrote the access-points marker still invented the twin, so that group alone is refused."""
        source = tmp_path / "ExampleSWC.arxml"
        anchor = "<SHORT-NAME>ExampleSWC_InternalBehavior</SHORT-NAME>"
        text = self.SOURCE.read_text(encoding="utf-8")
        assert text.count(anchor) == 1
        source.write_text(
            text.replace(
                anchor,
                anchor + f'<ADMIN-DATA><SDGS><SDG GID="SWCRAFT"><SD GID="{ACCESS_POINTS.sd_gid}">'
                f"{ACCESS_POINTS.text}</SD></SDG></SDGS></ADMIN-DATA>",
            ),
            encoding="utf-8",
            newline="\n",
        )
        project = init_project(tmp_path / "proj")

        with pytest.raises(ComponentExchangeError) as refused:
            import_component(str(source), str(project / "model"), dry_run=True)

        assert str(refused.value) == self.SENTENCE

    def test_the_data_types_marker_on_the_same_bytes_lets_the_twin_through(self, tmp_path: Path) -> None:
        """The marker is the only discriminator, and its key decides: the refused fixture with it imports the twin."""
        source = tmp_path / "ExampleSWC.arxml"
        anchor = "<SHORT-NAME>ExampleSWC_InternalBehavior</SHORT-NAME>"
        text = self.SOURCE.read_text(encoding="utf-8")
        source.write_text(
            text.replace(
                anchor,
                anchor + f'<ADMIN-DATA><SDGS><SDG GID="SWCRAFT"><SD GID="{DATA_TYPES.sd_gid}">'
                "any text</SD></SDG></SDGS></ADMIN-DATA>",
            ),
            encoding="utf-8",
            newline="\n",
        )
        project = init_project(tmp_path / "proj")

        report = import_component(str(source), str(project / "model"), dry_run=True)

        assert report.created_data_types == ["float32", "float32_impl"]

    def test_an_unmarked_file_with_no_twin_imports_as_the_marked_one_does(self, tmp_path: Path) -> None:
        """No false refusal: ``examples/basic`` exported now, its marker removed, answers as the marked file does."""
        marked = tmp_path / "ExampleSWC.arxml"
        export_component(str(REPO_ROOT / "examples" / "basic" / "model"), "ExampleSWC", str(marked))
        unmarked = tmp_path / "Unmarked.arxml"
        unmarked.write_text(
            _without_the_data_types_marker(marked.read_text(encoding="utf-8")), encoding="utf-8", newline="\n"
        )
        project = init_project(tmp_path / "proj")

        from_marked = import_component(str(marked), str(project / "model"), dry_run=True)
        from_unmarked = import_component(str(unmarked), str(project / "model"), dry_run=True)

        assert from_unmarked.render().replace(str(unmarked), str(marked)) == from_marked.render()
        assert from_unmarked.created_data_types == [
            "float32_base",
            "float32",
        ]  # the export's source-path order: Application, Base, Implementation


def _without_the_data_types_marker(text: str) -> str:
    """*text* without its one ``ADMIN-DATA``: the file an exporter writing no marker would write."""
    stripped, count = re.subn(r"\n *<ADMIN-DATA>.*?</ADMIN-DATA>", "", text, flags=re.DOTALL)
    assert count == 1, "precondition: exactly one ADMIN-DATA block"
    assert "ACCESS-POINTS" not in text, "precondition: the block holds the data-types marker alone"
    return stripped


class TestAComponentCarriesTheMappingSetsItNames:
    """A closure is the component's types and the mapping sets that pair them.

    Without its set the target would carry a ``rule:data-type.application-type-unmapped``
    finding the exporting project did not have, and a ``DATA-TYPE-MAPPING-REF`` onto an
    undeclared set is a dangling reference the writer refuses. The set travels narrowed to
    the closure, since a map the component does not speak drags in a type it does not own;
    re-importing into the exporting project therefore compares a subset.
    """

    def test_the_export_carries_the_named_set_narrowed_to_the_closure(self, tmp_path: Path) -> None:
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(physical_source_model(tmp_path), "TargetSwc", str(arxml))

        text = arxml.read_text(encoding="utf-8")
        assert "<SHORT-NAME>PhysMaps</SHORT-NAME>" in text
        assert "/DataTypes/Application/Spd_T" in text
        assert "Other_T" not in text, "a map the closure does not reach drags in a type the component never speaks"

    def test_the_closure_gains_the_stores_of_the_maps_it_keeps(self, tmp_path: Path) -> None:
        """The implementation side of a kept map is a reference the export must resolve."""
        arxml = tmp_path / "TargetSwc.arxml"
        report = export_component(physical_source_model(tmp_path), "TargetSwc", str(arxml))

        assert report.data_types == ["Spd_T", "u8", "u8b"]

    def test_the_round_trip_into_a_fresh_project_writes_the_set(self, tmp_path: Path) -> None:
        source_root = physical_source_model(tmp_path)
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        assert report.created_mapping_sets == ["PhysMaps"]
        written = yaml.safe_load(
            (model_element_path(project / "model", "PhysMaps", layer="mapping_sets")).read_text(encoding="utf-8")
        )
        assert without_uuids(written) == {
            "name": "PhysMaps",
            "maps": [{"application": "Spd_T", "implementation": "u8"}],
        }
        swc = yaml.safe_load((project / "model" / "swc" / "components" / "TargetSwc.yaml").read_text(encoding="utf-8"))
        assert swc["data_type_mappings"] == ["PhysMaps"]

    def test_the_imported_project_is_consistent(self, tmp_path: Path) -> None:
        """End to end: the physical type the component speaks is mapped in the target too."""
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(physical_source_model(tmp_path), "TargetSwc", str(arxml))
        project = init_project(tmp_path / "proj")

        import_component(str(arxml), str(project / "model"))

        result = check_cross_layer_consistency(str(project / "model"))
        assert [
            issue for issue in result.records if issue.rule.startswith(("data-type.", "mapping-set.", "swc."))
        ] == []

    def test_a_named_set_the_model_does_not_declare_refuses_the_export(self, tmp_path: Path) -> None:
        source_root = physical_source_model(tmp_path, named_sets=["NoSuchSet"])
        arxml = tmp_path / "TargetSwc.arxml"

        with pytest.raises(ComponentExchangeError) as refused:
            export_component(source_root, "TargetSwc", str(arxml))

        assert "NoSuchSet" in str(refused.value)
        assert not arxml.exists()

    def test_re_importing_into_the_exporting_project_reuses_the_wider_set(self, tmp_path: Path) -> None:
        """The narrowing's stated cost, answered: a subset of the target's set is not a divergence."""
        source_root = physical_source_model(tmp_path)
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))

        report = plan_component_import(str(arxml), source_root, dry_run=True).report

        assert report.reused_mapping_sets == ["PhysMaps"]
        assert report.created_mapping_sets == []

    def test_a_map_the_target_set_does_not_carry_extends_it(self, tmp_path: Path) -> None:
        """A pair the target's set says nothing about is added to it, planned as a rewrite of the set's file."""
        source_root = physical_source_model(tmp_path)
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        target = physical_source_model(tmp_path / "target")
        write_model_element(Path(target), {"name": "PhysMaps", "maps": []}, layer="mapping_sets")

        plan = plan_component_import(str(arxml), target, update=True, dry_run=True)

        assert plan.report.extended_mapping_sets == {"PhysMaps": ["Spd_T -> u8"]}
        assert plan.report.reused_mapping_sets == []
        [set_target] = [target for target in plan.targets if target.layer == "mapping_sets"]
        assert set_target.path == model_element_path(Path(target), "PhysMaps", layer="mapping_sets")
        assert set_target.payload == {"name": "PhysMaps", "maps": [{"application": "Spd_T", "implementation": "u8"}]}

    def test_a_map_the_target_set_spells_differently_is_a_conflict(self, tmp_path: Path) -> None:
        source_root = physical_source_model(tmp_path)
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(source_root, "TargetSwc", str(arxml))
        target = physical_source_model(tmp_path / "target")
        write_model_element(
            Path(target),
            {"name": "PhysMaps", "maps": [{"application": "Spd_T", "implementation": "u16"}]},
            layer="mapping_sets",
        )

        with pytest.raises(ComponentImportConflictError) as refused:
            plan_component_import(str(arxml), target, update=True, dry_run=True)

        assert "PhysMaps" in str(refused.value)


def _two_component_source(tmp_path: Path) -> str:
    """:func:`physical_source_model` with a second component ``OtherSwc`` on the same set, speaking ``Other_T``.

    Each export carries a different narrowing of one set under one name, the shape every
    assembly of components exported from one project has.
    """
    root = Path(physical_source_model(tmp_path))
    write_source_yaml(
        root / "interfaces" / "IOther.yaml",
        {
            "name": "IOther",
            "kind": "sender_receiver",
            "data_elements": [{"name": "other", "application_type": "Other_T"}],
        },
    )
    write_source_yaml(
        root / "swc" / "body" / "OtherSwc.yaml",
        {
            "name": "OtherSwc",
            "type": "application",
            "ports": [{"name": "pOther", "direction": "provide", "interface": "IOther"}],
            "data_type_mappings": ["PhysMaps"],
            "handle_termination_and_restart": "no_support",
        },
    )
    return str(root)


def _two_exports(tmp_path: Path) -> tuple[Path, Path]:
    source_root = _two_component_source(tmp_path)
    exports = tmp_path / "exports"
    exports.mkdir()
    for swc in ("TargetSwc", "OtherSwc"):
        export_component(source_root, swc, str(exports / f"{swc}.arxml"))
    return exports / "TargetSwc.arxml", exports / "OtherSwc.arxml"


class TestTwoComponentsExportedFromOneProjectAssemble:
    """Two components exported from one project assemble: a missing map extends the target's set.

    The exporter narrows a shared set to each closure and keeps its name, so two exports
    of one set disagree by construction. What is refused is a contradiction: one
    application type paired with two implementation types inside the set, or by any
    component across the sets it names as the whole import leaves them
    (:class:`TestNoImportLeavesOneApplicationTypeStoredTwoWays`).
    """

    @pytest.mark.parametrize("order", [("TargetSwc", "OtherSwc"), ("OtherSwc", "TargetSwc")])
    def test_both_import_in_either_order_and_the_project_builds(self, tmp_path: Path, order: tuple[str, str]) -> None:
        target_arxml, other_arxml = _two_exports(tmp_path)
        exports = {"TargetSwc": target_arxml, "OtherSwc": other_arxml}
        project = init_project(tmp_path / "proj")
        model = project / "model"

        first = import_component(str(exports[order[0]]), str(model))
        second = import_component(str(exports[order[1]]), str(model))

        assert first.created_mapping_sets == ["PhysMaps"]
        assert second.created_mapping_sets == []
        assert list(second.extended_mapping_sets) == ["PhysMaps"]
        written = yaml.safe_load(
            (model_element_path(model, "PhysMaps", layer="mapping_sets")).read_text(encoding="utf-8")
        )
        pairs = {"TargetSwc": ("Spd_T", "u8"), "OtherSwc": ("Other_T", "u16")}
        assert without_uuids(written) == {
            "name": "PhysMaps",
            "maps": [{"application": pairs[name][0], "implementation": pairs[name][1]} for name in order],
        }
        # The one finding a component import always leaves is the requirement
        # link, integration-owned content kept out of an export.
        result = check_cross_layer_consistency(str(model))
        assert [record.rule for record in result.records if "requirement" not in record.message] == []
        generate_arxml(str(model), str(tmp_path / "out.arxml"))

    def test_a_third_import_of_a_component_already_covered_reuses_the_extended_set(self, tmp_path: Path) -> None:
        target_arxml, other_arxml = _two_exports(tmp_path)
        project = init_project(tmp_path / "proj")
        model = project / "model"
        import_component(str(target_arxml), str(model))
        import_component(str(other_arxml), str(model))

        again = import_component(str(target_arxml), str(model))

        assert again.reused_mapping_sets == ["PhysMaps"]
        assert again.extended_mapping_sets == {}

    def test_the_dry_run_names_every_added_map_and_writes_nothing(self, tmp_path: Path) -> None:
        target_arxml, other_arxml = _two_exports(tmp_path)
        project = init_project(tmp_path / "proj")
        model = project / "model"
        import_component(str(target_arxml), str(model))
        before = files_of(model)

        report = import_component(str(other_arxml), str(model), dry_run=True)

        assert files_of(model) == before
        rendered = report.render()
        assert "EXTENDED 1 mapping set(s)\n  - PhysMaps: adds Other_T -> u16" in rendered
        assert report.written_paths == []

    def test_an_extended_set_keeps_its_uuid_over_an_earlier_new_element_stating_it(
        self, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        target_arxml, other_arxml = _two_exports(tmp_path)
        model = init_project(tmp_path / "proj") / "model"
        import_component(str(target_arxml), str(model))
        set_path = model_element_path(model, "PhysMaps", layer="mapping_sets")
        held = yaml.safe_load(set_path.read_text(encoding="utf-8"))["uuid"]
        tree = etree.parse(str(other_arxml))
        (swc,) = [node for node in tree.iter(f"{NS}APPLICATION-SW-COMPONENT-TYPE")]
        swc.set("UUID", held)
        other_arxml.write_bytes(etree.tostring(tree, xml_declaration=True, encoding="UTF-8"))

        report = import_component(str(other_arxml), str(model))

        assert list(report.extended_mapping_sets) == ["PhysMaps"]
        assert yaml.safe_load(set_path.read_text(encoding="utf-8"))["uuid"] == held
        (other,) = [each for each in read_swc_model(str(model)) if each.name == "OtherSwc"]
        assert other.uuid in fixed_uuids
        (line,) = report.uuid_lines
        assert "'OtherSwc'" in line and "'PhysMaps'" in line and repr(held) in line
        assert check_duplicate_uuids(str(model)).consistent

    def test_a_superset_is_merged_and_only_the_missing_map_is_added(self, tmp_path: Path) -> None:
        """A component speaking both types carries both maps; the target holds one."""
        source_root = Path(_two_component_source(tmp_path))
        both = yaml.safe_load((source_root / "swc" / "body" / "TargetSwc.yaml").read_text(encoding="utf-8"))
        both["ports"].append({"name": "pOther", "direction": "provide", "interface": "IOther"})
        write_source_yaml(source_root / "swc" / "body" / "TargetSwc.yaml", both)
        arxml = tmp_path / "Both.arxml"
        export_component(str(source_root), "TargetSwc", str(arxml))
        _, other_arxml = _two_exports(tmp_path / "second")
        project = init_project(tmp_path / "proj")
        model = project / "model"
        import_component(str(other_arxml), str(model))

        report = import_component(str(arxml), str(model))

        assert report.extended_mapping_sets == {"PhysMaps": ["Spd_T -> u8"]}
        written = yaml.safe_load(
            (model_element_path(model, "PhysMaps", layer="mapping_sets")).read_text(encoding="utf-8")
        )
        assert written["maps"] == [
            {"application": "Other_T", "implementation": "u16"},
            {"application": "Spd_T", "implementation": "u8"},
        ]

    def test_a_contradicting_map_is_refused_and_nothing_is_written(self, tmp_path: Path) -> None:
        target_arxml, other_arxml = _two_exports(tmp_path)
        project = init_project(tmp_path / "proj")
        model = project / "model"
        import_component(str(target_arxml), str(model))
        # The target's set already pairs the second component's type with another store.
        write_model_element(
            model,
            {
                "name": "PhysMaps",
                "maps": [
                    {"application": "Spd_T", "implementation": "u8"},
                    {"application": "Other_T", "implementation": "u8"},
                ],
            },
            layer="mapping_sets",
        )
        write_model_element(model, {"name": "Other_T", "kind": "application_type", "unit": "deg"})
        before = files_of(model)

        with pytest.raises(ComponentImportConflictError) as refused:
            import_component(str(other_arxml), str(model), update=True)

        assert "it maps 'Other_T' onto 'u16' where the target's set maps it onto 'u8'" in str(refused.value)
        assert files_of(model) == before

    def test_a_map_another_component_pairs_differently_through_a_second_set_is_refused(self, tmp_path: Path) -> None:
        """The one way an added map is not inert.

        A target component naming the set also names a second set pairing the same type with another store."""
        target_arxml, other_arxml = _two_exports(tmp_path)
        project = init_project(tmp_path / "proj")
        model = project / "model"
        import_component(str(target_arxml), str(model))
        write_model_element(
            model,
            {"name": "LegacyMaps", "maps": [{"application": "Other_T", "implementation": "u8"}]},
            layer="mapping_sets",
        )
        write_model_element(model, {"name": "Other_T", "kind": "application_type", "unit": "deg"})
        swc_file = model / "swc" / "components" / "TargetSwc.yaml"
        swc = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        swc["data_type_mappings"] = ["PhysMaps", "LegacyMaps"]
        write_source_yaml(swc_file, swc)
        before = files_of(model)

        with pytest.raises(ComponentImportConflictError) as refused:
            import_component(str(other_arxml), str(model))

        assert (
            "component 'TargetSwc' would map 'Other_T' onto 'u16' through set 'PhysMaps' "
            "and onto 'u8' through set 'LegacyMaps'"
        ) in str(refused.value)
        assert files_of(model) == before


_OTHER_PORT = {"name": "pOther", "direction": "provide", "interface": "IOther"}
_IOTHER = {
    "name": "IOther",
    "kind": "sender_receiver",
    "data_elements": [{"name": "other", "application_type": "Other_T"}],
}


def _maps(pairs: list[tuple[str, str]]) -> list[dict[str, str]]:
    return [{"application": application, "implementation": implementation} for application, implementation in pairs]


def _export_naming(
    tmp_path: Path,
    sets: dict[str, list[tuple[str, str]]],
    *,
    speaks_other: bool = False,
    unchecked: pytest.MonkeyPatch | None = None,
) -> Path:
    """``TargetSwc`` exported from a source whose sets are exactly *sets*, named in that order.

    ``speaks_other`` adds the second port, on ``Other_T``; a set pairing only a type the
    component does not speak travels empty. ``unchecked`` lifts, for this export alone,
    the closure check and the writer's refusal of sets pairing one application type two
    ways, so a test can build such a file as another tool would send it.
    """
    if unchecked is not None:
        from swcraft_tools.component_exchange import export as export_module
        from swcraft_tools.validator import ConsistencyResult
        from swcraft_tools.writer.arxml_generation import document as generation_document

        unchecked.setattr(
            export_module,
            "check_application_type_double_mapping",
            lambda _root: ConsistencyResult(consistent=True, records=()),
        )
        unchecked.setattr(generation_document, "check_application_type_double_mappings", lambda *_args: None)
    root = Path(physical_source_model(tmp_path / "importing", named_sets=list(sets)))
    for name, pairs in sets.items():
        write_model_element(root, {"name": name, "maps": _maps(pairs)}, layer="mapping_sets")
    if speaks_other:
        write_source_yaml(root / "interfaces" / "IOther.yaml", _IOTHER)
        swc_file = root / "swc" / "body" / "TargetSwc.yaml"
        swc = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
        swc["ports"].append(_OTHER_PORT)
        write_source_yaml(swc_file, swc)
    arxml = tmp_path / "TargetSwc.arxml"
    export_component(str(root), "TargetSwc", str(arxml))
    return arxml


def _mapping_target(tmp_path: Path, sets: dict[str, list[tuple[str, str]]], components: dict[str, list[str]]) -> Path:
    """A fresh project's model root holding the source's types, *sets* and *components*.

    Every data type is the source's own file, so only the mapping sets are decided; each
    component speaks ``Other_T`` and names the sets *components* gives it.
    """
    model = init_project(tmp_path / "proj") / "model"
    source = Path(physical_source_model(tmp_path / "types"))
    # The three data description layers, each in its own directory under `data_types/`.
    for path in sorted(
        [
            *source.glob("data_types/implementation/*.yaml"),
            *source.glob("data_types/base/*.yaml"),
            *source.glob("data_types/application/*.yaml"),
        ],
        key=lambda p: p.as_posix(),
    ):
        write_source_yaml(model / path.relative_to(source), yaml.safe_load(path.read_text(encoding="utf-8")))
    write_source_yaml(model / "interfaces" / "IOther.yaml", _IOTHER)
    for name, pairs in sets.items():
        write_model_element(model, {"name": name, "maps": _maps(pairs)}, layer="mapping_sets")
    for name, named in components.items():
        write_source_yaml(
            model / "swc" / "components" / f"{name}.yaml",
            {
                "name": name,
                "type": "application",
                "ports": [_OTHER_PORT],
                "data_type_mappings": named,
                "handle_termination_and_restart": "no_support",
            },
        )
    return model


def _assert_refused_and_untouched(tmp_path: Path, arxml: Path, model: Path, expected: list[str]) -> None:
    """The import and its dry run both refuse naming *expected*, write nothing, and leave a building target."""
    before = files_of(model)
    for dry_run in (True, False):
        with pytest.raises(ComponentImportConflictError) as refused:
            import_component(str(arxml), str(model), dry_run=dry_run)
        message = str(refused.value)
        assert message.startswith("component import aborted with nothing written: ")
        for sentence in expected:
            assert sentence in message
        assert str(tmp_path) not in message, "a refusal names no storage location (the path-free invariant)"
        assert files_of(model) == before
    result = check_cross_layer_consistency(str(model))
    assert [record.rule for record in result.records if "requirement" not in record.message] == []
    generate_arxml(str(model), str(tmp_path / "out.arxml"))


class TestNoImportLeavesOneApplicationTypeStoredTwoWays:
    """Decided over the sets the whole import leaves: no application type ends up stored two ways.

    Comparing each incoming set alone with the target misses three shapes that pair one application type with two
    implementation types; such a project is ``rule:data-type.application-type-double-mapped`` and a ``generate arxml``
    refusal (``[constr_1004]``'s *exactly one* half). One test per shape, then the cases the rule must not refuse.
    """

    def test_one_import_extending_two_sets_two_ways_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Shape 1: both extensions come in one import; a target component names both sets.

        The file violates ``[constr_1004]``, so SWCraft's export refuses to write it (the
        case below); the import's defence is exercised on one built with both refusals lifted.
        """
        arxml = _export_naming(
            tmp_path,
            {"PhysMaps": [("Spd_T", "u8")], "AltMaps": [("Spd_T", "u16")]},
            unchecked=monkeypatch,
        )
        monkeypatch.undo()
        model = _mapping_target(
            tmp_path,
            {"PhysMaps": [("Other_T", "u16")], "AltMaps": [("Other_T", "u16")]},
            {"OtherSwc": ["PhysMaps", "AltMaps"]},
        )

        _assert_refused_and_untouched(
            tmp_path,
            arxml,
            model,
            [
                "component 'OtherSwc' would map 'Spd_T' onto 'u8' through set 'PhysMaps' "
                "and onto 'u16' through set 'AltMaps'",
                "component 'TargetSwc' would map 'Spd_T' onto 'u8' through set 'PhysMaps' "
                "and onto 'u16' through set 'AltMaps'",
            ],
        )

    def test_swcrafts_own_export_refuses_a_component_whose_sets_pair_one_type_two_ways(self, tmp_path: Path) -> None:
        """The closure check refuses shape 1's source before the writer runs."""
        from swcraft_tools.component_exchange.export import ClosureValidationError

        with pytest.raises(ClosureValidationError, match=r"\[constr_1004\]"):
            _export_naming(tmp_path, {"PhysMaps": [("Spd_T", "u8")], "AltMaps": [("Spd_T", "u16")]})
        assert not (tmp_path / "TargetSwc.arxml").exists()

    def test_a_reused_second_set_pairing_the_extended_type_differently_is_refused(self, tmp_path: Path) -> None:
        """Shape 2: the imported component's second set is a plain reuse the target already maps differently."""
        arxml = _export_naming(
            tmp_path, {"PhysMaps": [("Spd_T", "u8")], "AltMaps": [("Other_T", "u16")]}, speaks_other=True
        )
        model = _mapping_target(
            tmp_path,
            {"PhysMaps": [("Other_T", "u16")], "AltMaps": [("Other_T", "u16"), ("Spd_T", "u16")]},
            {"OtherSwc": ["PhysMaps"]},
        )

        _assert_refused_and_untouched(
            tmp_path,
            arxml,
            model,
            [
                "component 'TargetSwc' would map 'Spd_T' onto 'u8' through set 'PhysMaps' "
                "and onto 'u16' through set 'AltMaps'"
            ],
        )

    def test_a_second_set_the_export_carries_empty_does_not_hide_the_targets_pairing(self, tmp_path: Path) -> None:
        """Shape 3: the second set travels empty, so it is reused, and the target's copy maps the type."""
        arxml = _export_naming(tmp_path, {"PhysMaps": [("Spd_T", "u8")], "AltMaps": [("Other_T", "u16")]})
        assert "<SHORT-NAME>AltMaps</SHORT-NAME>" in arxml.read_text(encoding="utf-8")
        model = _mapping_target(tmp_path, {"PhysMaps": [], "AltMaps": [("Spd_T", "u16")]}, {})

        _assert_refused_and_untouched(
            tmp_path,
            arxml,
            model,
            [
                "component 'TargetSwc' would map 'Spd_T' onto 'u8' through set 'PhysMaps' "
                "and onto 'u16' through set 'AltMaps'"
            ],
        )

    def test_two_sets_agreeing_on_one_implementation_type_are_not_refused(self, tmp_path: Path) -> None:
        """Agreement is not a contradiction: shape 1 with both extensions onto one store."""
        arxml = _export_naming(tmp_path, {"PhysMaps": [("Spd_T", "u8")], "AltMaps": [("Spd_T", "u8")]})
        model = _mapping_target(
            tmp_path,
            {"PhysMaps": [("Other_T", "u16")], "AltMaps": [("Other_T", "u16")]},
            {"OtherSwc": ["PhysMaps", "AltMaps"]},
        )

        report = import_component(str(arxml), str(model))

        assert report.extended_mapping_sets == {"PhysMaps": ["Spd_T -> u8"], "AltMaps": ["Spd_T -> u8"]}
        assert report.extended_mapping_set_components == {"PhysMaps": ["OtherSwc"], "AltMaps": ["OtherSwc"]}
        assert "  - PhysMaps: adds Spd_T -> u8 (named by OtherSwc)" in report.render()
        result = check_cross_layer_consistency(str(model))
        assert [record.rule for record in result.records if "requirement" not in record.message] == []
        generate_arxml(str(model), str(tmp_path / "out.arxml"))

    def test_a_double_mapping_that_stood_before_the_import_is_not_this_imports(self, tmp_path: Path) -> None:
        """A double mapping that stood before the import, and that it does not widen, is left as it stood.

        The defect is the target's and not silent: ``check-model`` reports the same component
        under ``rule:data-type.application-type-double-mapped`` before and after.
        """
        from swcraft_tools.validator import check_application_type_double_mapping

        arxml = _export_naming(tmp_path, {"PhysMaps": [("Spd_T", "u8")]})
        model = _mapping_target(
            tmp_path,
            {"PhysMaps": [("Other_T", "u16")], "AltMaps": [("Other_T", "u8")]},
            {"OtherSwc": ["PhysMaps", "AltMaps"]},
        )

        def reported() -> list[tuple[str, str]]:
            return [
                (record.rule, record.subjects[0].element)
                for record in check_application_type_double_mapping(str(model)).records
            ]

        assert reported() == [("data-type.application-type-double-mapped", "OtherSwc")]

        report = import_component(str(arxml), str(model))

        assert report.extended_mapping_sets == {"PhysMaps": ["Spd_T -> u8"]}
        assert reported() == [("data-type.application-type-double-mapped", "OtherSwc")]


class TestAnApplicationTypesPhysicsIsComparedExactly:
    """An application type's unit, conversion and range are compared exactly.

    The exported ARXML carries all three, so a target definition differing in any one is
    a conflict, never a silent reuse, ``--update`` included: a shared data type has no
    override.
    """

    _EXPORTED: dict[str, Any] = {
        "unit": "km/h",
        "conversion": {"factor": 0.1, "offset": 2.0},
        "range": {"min": 0.0, "max": 400.0},
    }

    @staticmethod
    def _source(tmp_path: Path, name: str, physics: dict[str, Any]) -> str:
        root = tmp_path / name
        for data_type in (
            {"name": "u8b", "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8"},
            {"name": "u8", "kind": "value_type", "base": "u8b"},
            {"name": "Spd_T", "kind": "application_type", **physics},
        ):
            write_source_yaml(model_element_path(root, data_type["name"], kind=data_type["kind"]), data_type)
        write_model_element(
            root, {"name": "PhysMaps", "maps": [{"application": "Spd_T", "implementation": "u8"}]}, layer="mapping_sets"
        )
        write_source_yaml(
            root / "interfaces" / "ISpeed.yaml",
            {
                "name": "ISpeed",
                "kind": "sender_receiver",
                "data_elements": [{"name": "speed", "application_type": "Spd_T"}],
            },
        )
        write_source_yaml(
            root / "swc" / "body" / "TargetSwc.yaml",
            {
                "name": "TargetSwc",
                "type": "application",
                "ports": [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}],
                "data_type_mappings": ["PhysMaps"],
                "handle_termination_and_restart": "no_support",
            },
        )
        return str(root)

    def test_identical_physics_is_reused_silently(self, tmp_path: Path) -> None:
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(self._source(tmp_path, "source", self._EXPORTED), "TargetSwc", str(arxml))
        target = self._source(tmp_path / "t", "target", self._EXPORTED)

        report = plan_component_import(str(arxml), target, update=True, dry_run=True).report

        assert report.reused_data_types == [
            "Spd_T",
            "u8b",
            "u8",
        ]  # the export's source-path order: Application, Base, Implementation
        assert report.created_data_types == []

    @pytest.mark.parametrize(
        ("field", "physics"),
        [
            pytest.param("unit", {**_EXPORTED, "unit": "m/s"}, id="unit"),
            pytest.param("conversion", {**_EXPORTED, "conversion": {"factor": 0.5, "offset": 2.0}}, id="factor"),
            pytest.param("conversion", {**_EXPORTED, "conversion": {"factor": 0.1, "offset": 3.0}}, id="offset"),
            pytest.param("range", {**_EXPORTED, "range": {"min": 0.0, "max": 500.0}}, id="range"),
        ],
    )
    def test_a_difference_in_any_physical_field_is_a_conflict(
        self, tmp_path: Path, field: str, physics: dict[str, Any]
    ) -> None:
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(self._source(tmp_path, "source", self._EXPORTED), "TargetSwc", str(arxml))
        target = self._source(tmp_path / "t", "target", physics)

        with pytest.raises(ComponentImportConflictError) as refused:
            plan_component_import(str(arxml), target, update=True, dry_run=True)

        assert "Spd_T" in str(refused.value), field


class TestAnEarlierReleasesApplicationViewImportsAsAnApplicationType:
    """An earlier release's ``{T}_AppView`` reads back as the ordinary application type it is.

    The view is an ``application_type``, the record field names it, and the set pairing it
    with the implementation type is written as the element it always was. The fixture is
    ``TwinBehindARecordView.arxml`` with the data-types marker added (without it the twin
    refusal fires first). Does not reach: an unmarked earlier-release file, which is
    still refused.
    """

    FIXTURE = (
        REPO_ROOT
        / "packages"
        / "tools"
        / "tests"
        / "fixtures"
        / "component_exchange"
        / "earlier_release"
        / "TwinBehindARecordView.arxml"
    )

    def _marked(self, tmp_path: Path) -> Path:
        anchor = "<SHORT-NAME>ExampleSWC_InternalBehavior</SHORT-NAME>"
        text = self.FIXTURE.read_text(encoding="utf-8")
        assert text.count(anchor) == 1
        marked = tmp_path / "MarkedRecordView.arxml"
        marked.write_text(
            text.replace(
                anchor,
                anchor + f'<ADMIN-DATA><SDGS><SDG GID="SWCRAFT"><SD GID="{DATA_TYPES.sd_gid}">'
                "any text</SD></SDG></SDGS></ADMIN-DATA>",
            ),
            encoding="utf-8",
            newline="\n",
        )
        return marked

    def test_the_view_is_written_as_an_application_type(self, tmp_path: Path) -> None:
        project = init_project(tmp_path / "proj")

        import_component(str(self._marked(tmp_path)), str(project / "model"))

        view = yaml.safe_load(
            (model_element_path(project / "model", "float32_AppView", kind="application_type")).read_text(
                encoding="utf-8"
            )
        )
        assert without_uuids(view) == {"name": "float32_AppView", "kind": "application_type"}

    def test_the_record_field_names_the_view_and_the_set_is_written(self, tmp_path: Path) -> None:
        project = init_project(tmp_path / "proj")

        report = import_component(str(self._marked(tmp_path)), str(project / "model"))

        record = yaml.safe_load(
            (model_element_path(project / "model", "Pose_T", kind="record")).read_text(encoding="utf-8")
        )
        assert without_uuids(record["fields"]) == [{"name": "x", "type": "float32_AppView"}]
        assert report.created_mapping_sets == ["DataTypeMappingSet"]
        written = yaml.safe_load(
            (model_element_path(project / "model", "DataTypeMappingSet", layer="mapping_sets")).read_text(
                encoding="utf-8"
            )
        )
        assert written["maps"] == [{"application": "float32_AppView", "implementation": "float32_impl"}]


# Three former defects on this path, each claimed end to end on a component
# export of `physical_source_model`.


def _physical_export(tmp_path: Path, *, edit: tuple[str, str] | None = None) -> Path:
    """``TargetSwc`` exported from :func:`physical_source_model`, optionally with one text edit."""
    arxml = tmp_path / "TargetSwc.arxml"
    export_component(physical_source_model(tmp_path), "TargetSwc", str(arxml))
    if edit is not None:
        text = arxml.read_text(encoding="utf-8")
        old, new = edit
        assert old in text
        arxml.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
    return arxml


class TestTheDataTypesNamespaceIsOpenToAMappingSetOnThisPathToo:
    """A mapping set may take a data type's or a generated form's name on this path.

    A mapping set lies in ``DataTypes/MappingSets``, apart from the data types and their
    generated forms, so each case is accepted: the set is written under its own name and
    the project passes the gate and the writer.
    """

    @staticmethod
    def _assert_accepted_and_built(arxml: Path, model_root: Path, out: Path) -> Any:
        report = import_component(str(arxml), str(model_root))
        # The one finding a component import always leaves is the requirement
        # link, integration-owned content kept out of an export.
        result = check_cross_layer_consistency(str(model_root))
        assert [record.rule for record in result.records if "requirement" not in record.message] == []
        generate_arxml(str(model_root), str(out))
        return report

    def test_an_incoming_set_named_like_a_target_data_type_is_accepted(self, tmp_path: Path) -> None:
        arxml = _physical_export(tmp_path)
        project = init_project(tmp_path / "proj")
        write_model_element(
            project / "model",
            {"name": "PhysMapsBase", "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8"},
        )
        write_model_element(project / "model", {"name": "PhysMaps", "kind": "value_type", "base": "PhysMapsBase"})

        report = self._assert_accepted_and_built(arxml, project / "model", tmp_path / "out.arxml")

        assert report.created_mapping_sets == ["PhysMaps"]
        assert (model_element_path(project / "model", "PhysMaps", layer="mapping_sets")).is_file()

    def test_an_incoming_set_named_like_a_generated_form_of_a_target_type_is_accepted(self, tmp_path: Path) -> None:
        arxml = _physical_export(tmp_path, edit=("PhysMaps", "Gear_Unit"))
        project = init_project(tmp_path / "proj")
        write_model_element(project / "model", {"name": "Gear", "kind": "application_type", "unit": "1"})

        report = self._assert_accepted_and_built(arxml, project / "model", tmp_path / "out.arxml")

        assert report.created_mapping_sets == ["Gear_Unit"]
        assert (model_element_path(project / "model", "Gear_Unit", layer="mapping_sets")).is_file()

    def test_an_incoming_type_named_like_a_target_set_is_accepted(self, tmp_path: Path) -> None:
        """The reverse direction: the set pre-dates the import, the type is new."""
        arxml = _physical_export(tmp_path)
        project = init_project(tmp_path / "proj")
        write_model_element(project / "model", {"name": "Spd_T", "maps": []}, layer="mapping_sets")

        report = self._assert_accepted_and_built(arxml, project / "model", tmp_path / "out.arxml")

        assert "Spd_T" in report.created_data_types
        assert (model_element_path(project / "model", "Spd_T", layer="mapping_sets")).is_file()

    def test_a_form_an_incoming_type_generates_named_like_a_target_set_is_accepted(self, tmp_path: Path) -> None:
        arxml = _physical_export(tmp_path)
        project = init_project(tmp_path / "proj")
        write_model_element(project / "model", {"name": "Spd_T_Range", "maps": []}, layer="mapping_sets")

        report = self._assert_accepted_and_built(arxml, project / "model", tmp_path / "out.arxml")

        assert "Spd_T" in report.created_data_types
        assert (model_element_path(project / "model", "Spd_T_Range", layer="mapping_sets")).is_file()

    def test_a_collision_wholly_inside_the_target_is_not_this_imports(self, tmp_path: Path) -> None:
        """At least one side must be new.

        An unrelated pre-existing collision does not make this component unimportable."""
        arxml = _physical_export(tmp_path)
        project = init_project(tmp_path / "proj")
        write_model_element(project / "model", {"name": "Old", "kind": "application_type"})
        write_model_element(project / "model", {"name": "Old", "maps": []}, layer="mapping_sets")

        report = import_component(str(arxml), str(project / "model"))

        assert report.created_mapping_sets == ["PhysMaps"]

    def test_the_accepted_import_leaves_a_project_the_gate_and_the_writer_accept(self, tmp_path: Path) -> None:
        arxml = _physical_export(tmp_path)
        project = init_project(tmp_path / "proj")

        import_component(str(arxml), str(project / "model"))

        # The one finding a component import always leaves is the requirement
        # link, integration-owned content kept out of an export.
        result = check_cross_layer_consistency(str(project / "model"))
        assert [record.rule for record in result.records if "requirement" not in record.message] == []
        generate_arxml(str(project / "model"), str(tmp_path / "out.arxml"))


class TestAnUncarriedApplicationCategoryDoesNotAbortTheImport:
    """``CATEGORY`` ``BOOLEAN`` is a property the model does not hold, not a lost element.

    It is a physics note, rendered by both importers, never a skip entry: its tag is not deferred, so a skip entry
    would refuse every such export with a message that says the type is imported.
    """

    NOTE = (
        "/DataTypes/Application/Spd_T: CATEGORY 'BOOLEAN' has no SWCraft kind of its own -- the type is imported and "
        "would be re-exported as CATEGORY 'VALUE'"
    )

    @staticmethod
    def _boolean_export(tmp_path: Path) -> Path:
        arxml = _physical_export(tmp_path)
        text = arxml.read_text(encoding="utf-8")
        start = text.index("<APPLICATION-PRIMITIVE-DATA-TYPE>")
        category = text.index("<CATEGORY>VALUE</CATEGORY>", start)
        assert text.index("<SHORT-NAME>Spd_T</SHORT-NAME>", start) < category
        text = text[:category] + "<CATEGORY>BOOLEAN</CATEGORY>" + text[category + len("<CATEGORY>VALUE</CATEGORY>") :]
        arxml.write_text(text, encoding="utf-8", newline="\n")
        return arxml

    def test_the_component_imports_and_the_category_is_a_note(self, tmp_path: Path) -> None:
        arxml = self._boolean_export(tmp_path)
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        assert report.swc_action == "created"
        assert "Spd_T" in report.created_data_types
        assert report.unread_physics_lines == [self.NOTE]
        assert self.NOTE in report.render()
        assert [line for line in report.skip_lines if "CATEGORY" in line] == []

    def test_a_dry_run_plans_it_the_same_way(self, tmp_path: Path) -> None:
        arxml = self._boolean_export(tmp_path)
        project = init_project(tmp_path / "proj")

        plan = plan_component_import(str(arxml), str(project / "model"), dry_run=True)

        assert plan.report.unread_physics_lines == [self.NOTE]


class TestAnOlderSwcraftEnumExportStillImports:
    """A component export from SWCraft 0.13 or earlier: its enum's ``CATEGORY`` is ``TEXTTABLE``.

    The writer writes ``VALUE`` (``_emit_enum_type`` says why), so the importer adds one physics note per
    enum it creates, never a skip entry. The notes are narrowed to the types this plan writes
    (``created_type_source_paths`` in ``component_exchange/import_.py::_report_lines``), so a project already
    holding the enum reuses it silently. The older file is this release's export with that one category line
    substituted.
    """

    NOTE = (
        "/DataTypes/Application/Gear_T: CATEGORY 'TEXTTABLE' is imported as an enum -- the type would be "
        "re-exported as CATEGORY 'VALUE'"
    )

    @staticmethod
    def _older_export(tmp_path: Path) -> Path:
        _, arxml = export_target(tmp_path)
        older, substituted = rewrite_enum_type_category(arxml.read_bytes(), "VALUE", "TEXTTABLE")
        assert substituted == 1
        target = tmp_path / "TargetSwc-0.13.arxml"
        target.write_bytes(older)
        return target

    def test_this_releases_export_carries_no_category_note(self, tmp_path: Path) -> None:
        """The negative control: the enum written ``VALUE`` imports with no note."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        assert "Gear_T" in report.created_data_types
        assert [line for line in report.unread_physics_lines if "CATEGORY" in line] == []

    def test_a_fresh_import_notes_the_enum_once_and_exits_zero(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        arxml = self._older_export(tmp_path)
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"), dry_run=True)
        assert report.swc_action == "created"
        assert "Gear_T" in report.created_data_types
        assert report.unread_physics_lines == [self.NOTE]
        assert [line for line in report.skip_lines if "CATEGORY" in line] == []

        argv = ["swcraft", "import", "component", "--source", str(arxml), "--project", str(project / "swcraft.yaml")]
        monkeypatch.setattr("sys.argv", argv)
        main()
        out = capsys.readouterr().out
        assert out.count(self.NOTE) == 1, out
        written = yaml.safe_load(
            (model_element_path(project / "model", "Gear_T", kind="enum")).read_text(encoding="utf-8")
        )
        assert written["kind"] == "enum"
        assert [literal["name"] for literal in written["literals"]] == ["PARK", "DRIVE"]

    def test_an_update_over_a_project_holding_the_enum_reuses_it_with_no_note(self, tmp_path: Path) -> None:
        _, current = export_target(tmp_path / "current")
        arxml = self._older_export(tmp_path)
        project = init_project(tmp_path / "proj")
        import_component(str(current), str(project / "model"))
        before = files_of(project / "model")

        report = import_component(str(arxml), str(project / "model"), update=True)

        assert report.swc_action == "unchanged"
        assert "Gear_T" in report.reused_data_types
        assert report.created_data_types == []
        assert report.unread_physics_lines == []
        assert report.written_paths == []
        assert files_of(project / "model") == before


class TestAHalfMapRefusesTheComponentImport:
    """A ``DATA-TYPE-MAP`` with one side absent refuses the component import.

    The reader never drops such a map silently, which would leave a project ``check-model`` and ``generate arxml``
    refuse. It records it under the non-deferred ``DATA-TYPE-MAP``
    tag, so this path refuses, as it refuses a map the mapper cannot carry. SWCraft's own
    exports never write a half map, so the refusal reaches a hand-edited or foreign file
    only; ``test_arxml_import_mapping_sets.py`` claims the ``import model`` half, where it
    is a report line.
    """

    LINE = (
        "DATA-TYPE-MAP /DataTypes/MappingSets/PhysMaps/DATA-TYPE-MAPS: a DATA-TYPE-MAP [0] with no "
        "IMPLEMENTATION-DATA-TYPE-REF pairs nothing -- the map is dropped"
    )

    @staticmethod
    def _half_map_export(tmp_path: Path) -> Path:
        arxml = _physical_export(tmp_path)
        text = arxml.read_text(encoding="utf-8")
        start = text.index("<DATA-TYPE-MAP>")
        ref_start = text.index("<IMPLEMENTATION-DATA-TYPE-REF", start)
        ref_end = text.index("</IMPLEMENTATION-DATA-TYPE-REF>", ref_start) + len("</IMPLEMENTATION-DATA-TYPE-REF>")
        assert ref_end < text.index("</DATA-TYPE-MAP>", start)
        arxml.write_text(text[:ref_start] + text[ref_end:], encoding="utf-8", newline="\n")
        return arxml

    def test_the_import_is_refused_and_nothing_is_written(self, tmp_path: Path) -> None:
        arxml = self._half_map_export(tmp_path)
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")

        with pytest.raises(LossyComponentImportError) as caught:
            import_component(str(arxml), str(project / "model"))

        assert self.LINE in caught.value.skip_lines
        assert files_of(project / "model") == before

    def test_a_dry_run_is_refused_the_same_way(self, tmp_path: Path) -> None:
        arxml = self._half_map_export(tmp_path)
        project = init_project(tmp_path / "proj")

        with pytest.raises(LossyComponentImportError) as caught:
            plan_component_import(str(arxml), str(project / "model"), dry_run=True)

        assert self.LINE in caught.value.skip_lines

    def test_the_whole_export_still_imports(self, tmp_path: Path) -> None:
        """The negative control: the same export with both sides imports and carries the pair."""
        project = init_project(tmp_path / "proj")

        report = import_component(str(_physical_export(tmp_path)), str(project / "model"))

        assert report.created_mapping_sets == ["PhysMaps"]


class TestAComponentExportRefusesAnUnmappedPhysicalType:
    """A component export refuses a physical type its sets do not map.

    The closure keeps every map whose application side the component's interfaces reach,
    so narrowing removes nothing this rule asks for; the export never writes a ``[constr_1004]``-violating file with
    ``STATUS ok`` on a project the gate refuses, at the boundary where the file reaches an RTE.
    """

    def test_a_component_naming_no_set_is_refused_and_nothing_is_written(self, tmp_path: Path) -> None:
        source = physical_source_model(tmp_path, named_sets=[])
        output = tmp_path / "TargetSwc.arxml"

        with pytest.raises(ClosureValidationError, match="'TargetSwc' speaks type 'Spd_T'"):
            export_component(source, "TargetSwc", str(output))

        assert not output.exists()
        assert not Path(f"{output}.tmp").exists()

    def test_the_all_components_export_reports_it_failed(self, tmp_path: Path) -> None:
        source = physical_source_model(tmp_path, named_sets=[])

        reports = export_all_components(source, str(tmp_path / "out"))

        assert [(report.swc, report.status) for report in reports] == [("TargetSwc", "failed")]
        assert "'TargetSwc' speaks type 'Spd_T'" in (reports[0].error or "")

    def test_the_narrowed_set_still_carries_the_pair_the_ports_need(self, tmp_path: Path) -> None:
        """The narrowed set still carries the pair the port needs, so the export is accepted.

        ``PhysMaps`` also maps ``Other_T``, which the closure does not reach and drops.
        """
        output = tmp_path / "TargetSwc.arxml"

        report = export_component(physical_source_model(tmp_path), "TargetSwc", str(output))

        assert report.status == "ok"
        assert "Other_T" not in output.read_text(encoding="utf-8")


# External interface and type stubs in the TARGET project


class TestATargetProjectHoldingExternalStubs:
    """``import component`` over a project that holds external stubs.

    A component file carries no stub; a stub reaches the target side only. An incoming
    definition named like a stub cannot be compared with it, so it is a conflict naming
    the stub; a stub emits no ``SHORT-NAME``, so the reserved-name guard does not count
    it, or it would be stricter than the writer.
    """

    @staticmethod
    def _stub(model_root: Path, layer: str, name: str) -> None:
        if layer == "interfaces":
            interface_stub(model_root, name, f"/Foreign/PortInterfaces/{name}", "SENDER-RECEIVER-INTERFACE")
        else:
            type_stub(model_root, name, f"/Foreign/ImplementationDataTypes/{name}", "IMPLEMENTATION-DATA-TYPE")

    def test_an_import_beside_unrelated_stubs_plans_and_writes_what_it_does_without_them(
        self, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        _, arxml = export_target(tmp_path)
        plain = init_project(tmp_path / "plain")
        fixed_uuids.clear()  # each scaffold mints its root composition's one value: both get fixed_uuid(1)
        stubbed = init_project(tmp_path / "stubbed")
        self._stub(stubbed / "model", "interfaces", "IForeignSR")
        self._stub(stubbed / "model", "implementation_types", "ForeignT")
        stubs_before = {
            relative: data for relative, data in files_of(stubbed / "model").items() if "Foreign" in relative
        }
        assert len(stubs_before) == 2

        plain_report = import_component(str(arxml), str(plain / "model"))
        del fixed_uuids[1:]  # both imports mint the same values, from fixed_uuid(2) on
        stubbed_report = import_component(str(arxml), str(stubbed / "model"))

        for attribute in (
            "swc_action",
            "created_interfaces",
            "created_data_types",
            "reused_interfaces",
            "reused_data_types",
        ):
            assert getattr(stubbed_report, attribute) == getattr(plain_report, attribute), attribute
        plain_tree, stubbed_tree = files_of(plain / "model"), files_of(stubbed / "model")
        assert {k: v for k, v in stubbed_tree.items() if k not in stubs_before} == plain_tree
        assert {k: stubbed_tree[k] for k in stubs_before} == stubs_before

    @pytest.mark.parametrize(("layer", "name"), [("interfaces", "ISpeed"), ("implementation_types", "Speed_T")])
    def test_an_incoming_definition_named_like_a_target_stub_is_a_conflict_naming_the_stub(
        self, tmp_path: Path, layer: str, name: str
    ) -> None:
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        self._stub(model_root, layer, name)
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError) as exc_info:
            import_component(str(arxml), str(model_root))

        lines = [entry for entry in exc_info.value.conflicts if f"'{name}'" in entry]
        assert len(lines) == 1, exc_info.value.conflicts
        assert "external stub" in lines[0]
        assert "representable difference" not in lines[0]
        assert files_of(model_root) == before

    @pytest.mark.parametrize(("layer", "name"), [("interfaces", "ISpeed"), ("implementation_types", "Speed_T")])
    def test_an_incoming_definition_whose_stub_import_model_named_ext0_is_still_a_conflict(
        self, tmp_path: Path, layer: str, name: str
    ) -> None:
        """A target stub named ``<leaf>_ext<X>`` is found by its exact ``external_ref``, the incoming path.

        The incoming definition stays a conflict naming both.
        """
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        if layer == "interfaces":
            path = f"/PortInterfaces/{name}"
            interface_stub(model_root, f"{name}_ext0", path, "SENDER-RECEIVER-INTERFACE")
        else:
            path = f"/DataTypes/Implementation/{name}"
            type_stub(model_root, f"{name}_ext0", path, "IMPLEMENTATION-DATA-TYPE")
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError) as exc_info:
            import_component(str(arxml), str(model_root))

        lines = [entry for entry in exc_info.value.conflicts if f"'{name}'" in entry]
        assert len(lines) == 1, exc_info.value.conflicts
        assert f"is an external stub in the target project as '{name}_ext0'" in lines[0]
        assert path in lines[0]
        assert files_of(model_root) == before

    @pytest.mark.parametrize(("layer", "name"), [("interfaces", "ISpeed"), ("implementation_types", "Speed_T")])
    def test_a_target_stub_of_the_same_leaf_but_another_path_is_another_element_and_the_incoming_one_is_created(
        self, tmp_path: Path, layer: str, name: str
    ) -> None:
        """A stub of the same leaf but another path is another element: the import creates ``ISpeed`` beside it."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        if layer == "interfaces":
            interface_stub(model_root, f"{name}_ext0", f"/Foreign/PortInterfaces/{name}", "SENDER-RECEIVER-INTERFACE")
        else:
            type_stub(
                model_root, f"{name}_ext0", f"/Foreign/ImplementationDataTypes/{name}", "IMPLEMENTATION-DATA-TYPE"
            )

        report = import_component(str(arxml), str(model_root))

        created = report.created_interfaces if layer == "interfaces" else report.created_data_types
        assert name in created
        directory = "interfaces" if layer == "interfaces" else "data_types/implementation"
        assert (model_root / directory / f"{name}_ext0.yaml").exists()

    @staticmethod
    def _component_stub(model_root: Path, name: str, external_ref: str = "/Foreign/ComponentTypes/TargetSwc") -> None:
        write_source_yaml(
            model_root / "swc" / "external" / f"{name}.yaml",
            {
                "name": name,
                "type": "application",
                "external": True,
                "external_ref": external_ref,
                "external_dest": "APPLICATION-SW-COMPONENT-TYPE",
                "ports": [],
                "runnables": [],
            },
        )

    @pytest.mark.parametrize("update", [False, True], ids=["default", "update=True"])
    def test_an_incoming_component_whose_stub_import_model_named_ext0_is_a_conflict_update_does_not_resolve(
        self, tmp_path: Path, update: bool
    ) -> None:
        """A component stub ``TargetSwc_ext0`` for the incoming path is found by ``external_ref``: a conflict.

        ``--update`` does not resolve it: the replacement would take the stub's file while
        the prototypes still name the stub.
        """
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        self._component_stub(model_root, "TargetSwc_ext0", "/ComponentTypes/TargetSwc")
        before = files_of(model_root)

        with pytest.raises(ComponentImportConflictError) as exc_info:
            import_component(str(arxml), str(model_root), update=update)

        lines = [entry for entry in exc_info.value.conflicts if "'TargetSwc'" in entry]
        assert len(lines) == 1, exc_info.value.conflicts
        assert "is an external stub in the target project as 'TargetSwc_ext0'" in lines[0]
        assert "--update does not replace a stub of another name" in lines[0]
        assert "/ComponentTypes/TargetSwc" in lines[0]
        assert files_of(model_root) == before

    def test_a_component_stub_of_the_same_leaf_but_another_path_is_another_element(self, tmp_path: Path) -> None:
        """A component stub of the same leaf but another path is another element, created beside it."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        self._component_stub(model_root, "TargetSwc_ext0", "/Foreign/ComponentTypes/TargetSwc")

        import_component(str(arxml), str(model_root))

        assert (model_root / "swc" / "external" / "TargetSwc_ext0.yaml").exists()
        assert list(model_root.glob("swc/*/TargetSwc.yaml"))

    def test_a_component_stub_of_the_incoming_name_keeps_the_diverges_conflict_and_update_replaces_it(
        self, tmp_path: Path
    ) -> None:
        """The contrast: a stub named ``TargetSwc`` (by hand) is found by name, as it always was.

        It takes the *diverges* conflict, and ``--update`` replaces the stub with the component."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        self._component_stub(model_root, "TargetSwc")

        with pytest.raises(ComponentImportConflictError) as exc_info:
            import_component(str(arxml), str(model_root))
        assert any("SWC 'TargetSwc' already exists" in entry for entry in exc_info.value.conflicts)

        report = import_component(str(arxml), str(model_root), update=True)

        assert report.swc_action == "updated"
        replaced = {swc.name: swc for swc in read_swc_model(model_root)}["TargetSwc"]
        assert not replaced.external

    @pytest.mark.parametrize(
        ("layer", "name"),
        [("implementation_types", "Gear_T_CompuMethod"), ("interfaces", "ISpeed_speed_Init")],
        ids=["compu-method-form", "init-constant-form"],
    )
    def test_a_stub_named_like_a_generated_form_is_no_reserved_name_violation(
        self, tmp_path: Path, layer: str, name: str
    ) -> None:
        """The writer emits nothing for a stub, so its name occupies no ``SHORT-NAME``.

        The merged project generates, and the import accepts it the same way."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        model_root = project / "model"
        self._stub(model_root, layer, name)

        report = import_component(str(arxml), str(model_root))

        assert report.swc_action == "created"
        generate_arxml(str(model_root), str(tmp_path / "merged.arxml"))
        assert (tmp_path / "merged.arxml").is_file()


class TestAnInfinitePhysicalLimitIsRepresentedInTheComponentReport:
    """An own-side infinite ``PHYS-CONSTRS`` limit is carried as the absent bound and never aborts.

    Its line renders under *Represented in another form* below the type's lines; it is no
    skip entry. Two shapes: ``Spd_T``'s inline range, and a standalone ``data_constr``
    element keyed by the constraint's path, which a filter keeping created type paths
    alone would drop.
    """

    REPRESENTED = "infinite physical limit represented as an absent bound"
    HEADING = "Represented in another form (the value is carried, spelled as the model spells it):"

    @staticmethod
    def _standalone_export(tmp_path: Path, upper: str) -> Path:
        """``TargetSwc``'s export, ``Spd_T`` naming a ``data_constr`` element, its upper limit respelled *upper*."""
        root = Path(physical_source_model(tmp_path))
        speed = model_element_path(root, "Spd_T", kind="application_type")
        document = yaml.safe_load(speed.read_text(encoding="utf-8"))
        del document["range"]
        document["data_constr_ref"] = "SpdLimits"
        write_source_yaml(speed, document)
        write_model_element(root, {"name": "SpdLimits", "min": 0, "max": 400}, layer="data_constraints")
        arxml = tmp_path / "TargetSwc.arxml"
        export_component(str(root), "TargetSwc", str(arxml))
        text = arxml.read_text(encoding="utf-8")
        closed = '<UPPER-LIMIT INTERVAL-TYPE="CLOSED">400</UPPER-LIMIT>'
        assert text.count(closed) == 1
        arxml.write_text(text.replace(closed, upper), encoding="utf-8", newline="\n")
        return arxml

    @pytest.mark.parametrize(
        "upper",
        [
            pytest.param("<UPPER-LIMIT>INF</UPPER-LIMIT>", id="inf"),
            pytest.param('<UPPER-LIMIT INTERVAL-TYPE="INFINITE">400</UPPER-LIMIT>', id="infinite-with-a-number"),
        ],
    )
    def test_an_inline_range(self, tmp_path: Path, upper: str) -> None:
        arxml = _physical_export(tmp_path, edit=('<UPPER-LIMIT INTERVAL-TYPE="CLOSED">400</UPPER-LIMIT>', upper))
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        assert report.swc_action == "created"
        assert "Spd_T" in report.created_data_types
        speed = yaml.safe_load(
            model_element_path(project / "model", "Spd_T", kind="application_type").read_text(encoding="utf-8")
        )
        assert speed["range"] == {"min": 0}
        assert report.represented_lines == [
            "/DataTypes/Application/Spd_T: DATA-CONSTR /DataTypes/Application/Spd_T_Range PHYS-CONSTRS "
            f"UPPER-LIMIT: {self.REPRESENTED}"
        ]
        assert report.unread_physics_lines == []
        assert [line for line in report.skip_lines if "LIMIT" in line] == []
        rendered = report.render()
        assert rendered.index("Spd_T") < rendered.index(self.HEADING)
        assert f"  - {report.represented_lines[0]}" in rendered.split(self.HEADING, 1)[1]

    def test_a_standalone_constraint(self, tmp_path: Path) -> None:
        arxml = self._standalone_export(tmp_path, "<UPPER-LIMIT>+INF</UPPER-LIMIT>")
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        assert report.created_elements.get("data_constraints") == ["SpdLimits"]
        constraint = yaml.safe_load(
            model_element_path(project / "model", "SpdLimits", layer="data_constraints").read_text(encoding="utf-8")
        )
        assert (constraint.get("min"), "max" in constraint) == (0, False)
        assert report.represented_lines == [
            f"/DataTypes/Constraints/SpdLimits: PHYS-CONSTRS UPPER-LIMIT: {self.REPRESENTED}"
        ]
        assert self.HEADING in report.render()

    def test_a_reused_constraint_carries_no_line(self, tmp_path: Path) -> None:
        """Narrowed to what the plan creates: a reused constraint carries no line.

        A constraint the target already holds equal is reused,
        and a line about it would be a line about the target's own file."""
        arxml = self._standalone_export(tmp_path / "first", "<UPPER-LIMIT>+INF</UPPER-LIMIT>")
        project = init_project(tmp_path / "proj")
        import_component(str(arxml), str(project / "model"))

        report = import_component(str(arxml), str(project / "model"), update=True)

        assert report.represented_lines == []
