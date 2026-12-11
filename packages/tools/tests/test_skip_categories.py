"""Every skipped element carries whose problem it is: the entry, the enums, the release, the mappers.

The import report sorts its losses into three sections -- defects of the export, not supported by SWCraft, outside
the file -- and the section is a **field of the skip entry**, chosen where the entry is recorded and never guessed
from its text. This module holds:

- the closed :class:`SkipCategory` and :class:`StandardRule`: a defect cites exactly one rule, nothing else any;
- :meth:`SkipLog.first_at`, :meth:`SkipLog.record_chained` and :func:`merge.record_chained_to`, through which a
  chained entry inherits its root's category and rule (``chain_skip`` decides by the cause);
- the declared release (``ImportModel.declared_schema``, ``declared_release``), read as the XSD gate reads it, and
  ``ImportModel.variant_rich``; :func:`cite`, the one printed citation;
- the reader's sites: a duplicate full path is ``[constr_2508]`` unless the file is variant-rich;
- the mappers' declared / outside-the-file splits, each half with its own sentence, and their cited cases.

Connectors and compositions, chain inheritance and the AST gates over every record site's category and effect
are ``test_skip_categories_connectors.py``'s.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from arxml_import_shapes_support import raw_element
from behaviour_losses_support import BEHAVIOUR, MINIMAL_SWC, NS, RUNNABLE, add_xml
from lxml import etree
from skip_category_support import (
    CATEGORY_EXPORT_DEFECT,
    CATEGORY_NOT_SUPPORTED,
    SWC_PATH,
    assert_duplicate_under_one_parent,
    com_spec_model,
    one_swc_skip,
    operation_event,
    runnable,
    swc_model,
    write_access,
)
from swcraft_tools.arxml_import import ExportDecisions, MappedInterfaces, map_data_types, map_interfaces, map_swcs
from swcraft_tools.arxml_import.merge import (
    narrow_to_selection,
    record_chained_to,
)
from swcraft_tools.arxml_import.merge_verdict import decide_merges
from swcraft_tools.arxml_import.port_mapping import PortScope, map_ports
from swcraft_tools.arxml_import.type_mapping import _map_init_value
from swcraft_tools.arxml_import.unresolved import UnresolvedReferences
from swcraft_tools.arxml_reader import (
    FALLBACK_JUDGING_RELEASE,
    VARIANT_RICH_DUPLICATE_CLAUSE,
    AppArrayDataTypeInfo,
    AppPrimitiveDataTypeInfo,
    AppRecordDataTypeInfo,
    CompuMethodInfo,
    CompuScaleInfo,
    ConstantRecord,
    ConstantRecordField,
    ConstantScalar,
    CSArgumentInfo,
    CSInterfaceInfo,
    CSOperationInfo,
    ImplDataTypeInfo,
    ImportModel,
    RecordElementInfo,
    SkipCategory,
    SkipEntry,
    SkipLog,
    SkipReason,
    StandardRule,
    SwBaseTypeInfo,
    SwcInfo,
    SwcPortInfo,
    cite,
    duplicate_name_reason,
    read_arxml,
)
from swcraft_tools.arxml_validation import _declared_schema_filename
from swcraft_tools.arxml_version import NAMESPACE, XSI_NAMESPACE, ArxmlVersion
from swcraft_tools.data_description import DataDescription
from swcraft_tools.schema import EnumDataType, EnumLiteral
from test_arxml_import_interfaces import _constant, _model_with_types, _one_init, _with_interface
from test_arxml_import_types import _a_base_type_named_where_an_implementation_type_belongs

# ---------------------------------------------------------------------------
# The entry and the two enums
# ---------------------------------------------------------------------------


class TestTheEnums:
    def test_the_category_has_exactly_three_members(self) -> None:
        assert [member.name for member in SkipCategory] == ["EXPORT_DEFECT", "NOT_SUPPORTED", "OUTSIDE_FILE"]

    def test_the_rule_table_is_the_closed_set_of_twenty_one(self) -> None:
        """The closed rule table; each rule read in both releases, the same id and the same normative text.

        ``[constr_1202]`` and ``[constr_1204]`` are covered by ``[TPS_SWCT_01113]``; ``[constr_1221]``,
        ``[TPS_GST_00020]`` and ``[TPS_GST_00057]`` are the mapper defects' rules. ``[constr_1017]`` (SWCT
        R4.2.2 :15613, R4.3.0 :16760); ``[TPS_SWCT_01219]`` (R4.2.2 :7734, R4.3.0 :8221), ``[constr_1174]``
        (:4016, :4369) and ``[constr_1277]`` (:25448, :28306), the rules ``check-model`` refuses an imported
        model by; ``[constr_2025]`` (System Template R4.2.2 :26114, R4.3.0 :30512) and the ``CIdentifier``
        primitive's class table (GST R4.2.2 Table 4.31 :3203, R4.3.0 Table 4.49 :3910) -- the one value that
        is not an id, since no rule restates the pattern; ``[constr_1375]`` (SWCT R4.2.2 :17401 with Table
        5.74, R4.3.0 :18891 with Table 5.78), cited for its ``CompuScale.shortLabel`` row, ``N/A`` in the
        ``LINEAR`` column; ``[constr_1225]`` (SWCT R4.2.2 :15421, R4.3.0 :16544) and ``[constr_1284]``
        (:20008, :21951) -- the second the one member whose list of categories differs, cited only where
        the two agree; ``[constr_1385]`` (SWCT R4.2.2 :21119, R4.3.0 :23522); ``[constr_1221]`` for its two
        sentences (:21113, :23511)."""
        assert {member.name: member.value for member in StandardRule} == {
            "INSTANCE_REF_CONTEXT": "constr_2530",
            "INSTANCE_REF_PATH": "TPS_GST_00162",
            "SHORT_NAME_UNIQUE": "constr_2508",
            "DELEGATION_SAME_KIND": "constr_1032",
            "ONE_CONNECTOR_PER_PAIR": "constr_1086",
            "DELEGATION_INSIDE_COMPOSITION": "constr_1088",
            "CONNECT_PROVIDE_TO_REQUIRE": "TPS_SWCT_01113",
            "CONNECT_SAME_INTERFACE_KIND": "constr_1036",
            "APPLICATION_VALUE_FOR_AN_APPLICATION_PRIMITIVE": "constr_1221",
            "TABLE_INIT_IS_A_TEXT_VALUE": "constr_1225",
            "TEXT_VALUE_UNDER_A_TABLE_ONLY": "constr_1284",
            "NO_APPLICATION_VALUE_FOR_AN_IMPLEMENTATION_TYPE": "constr_1385",
            "REFERENCE_DESTINATION_TYPE": "TPS_GST_00020",
            "SHORT_NAME_REQUIRED": "TPS_GST_00057",
            "CALIBRATION_ACCESS_SUPPORTED": "constr_1017",
            "QUEUED_COM_SPEC_DEFINED": "TPS_SWCT_01219",
            "NO_SERVICE_PORT_ON_A_COMPOSITION": "constr_1174",
            "NO_QUEUED_RECEIVE_BY_VALUE": "constr_1277",
            "SYMBOL_UNIQUE": "constr_2025",
            "C_IDENTIFIER_FORM": "GST primitive CIdentifier",
            "COMPU_ATTRIBUTES_BY_CATEGORY": "constr_1375",
            # `[TPS_SWCT_01521]` (SWCT R4.2.2 :24930, R4.3.0 :27691) and `[constr_2026]` (:24934, :27695).
            "LOCAL_VARIABLE_REFERENCE": "TPS_SWCT_01521",
            "LOCAL_VARIABLE_OWNER": "constr_2026",
            # `[constr_2020]` (SWCT R4.2.2 :25331, R4.3.0 :28449) and `[constr_1103]` (:7950, :8450).
            "NO_QUEUED_IMPLICIT_READ": "constr_2020",
            "NO_ENABLE_UPDATE_FOR_AN_IMPLICIT_READ": "constr_1103",
            # `[constr_2022]` (SWCT R4.2.2 :25868, R4.3.0 :28782), `[constr_2023]` (:25875, :28789) and
            # `[constr_1259]` (:24057, :26717); `[constr_2006]` (:26048, :28964), whose count differs (exactly one,
            # at most one) and which is cited only where the release it names forbids what the file states.
            "CALL_SYNCHRONY_EXCLUSIVE": "constr_2022",
            "CALL_TIMEOUTS_IDENTICAL": "constr_2023",
            "NO_RESULT_POINT_IN_AN_INIT_RUNNABLE": "constr_1259",
            "ONE_RESULT_POINT_PER_CALL": "constr_2006",
        }


class TestTheEntry:
    def test_record_without_a_category_is_a_type_error(self) -> None:
        with pytest.raises(TypeError):
            SkipLog().record("/P/X", "TAG", "reason", effect="abort")  # type: ignore[call-arg]

    def test_an_entry_without_a_category_is_a_type_error(self) -> None:
        with pytest.raises(TypeError):
            SkipEntry(path="/P/X", tag="TAG", reason="reason", effect="abort")  # type: ignore[call-arg]

    def test_a_defect_without_a_rule_raises(self) -> None:
        with pytest.raises(ValueError, match="must cite"):
            SkipLog().record("/P/X", "TAG", "reason", category=SkipCategory.EXPORT_DEFECT, effect="abort")

    @pytest.mark.parametrize("category", [SkipCategory.NOT_SUPPORTED, SkipCategory.OUTSIDE_FILE])
    def test_a_non_defect_with_a_rule_raises(self, category: SkipCategory) -> None:
        with pytest.raises(ValueError, match="only an export defect"):
            SkipLog().record(
                "/P/X", "TAG", "reason", category=category, rule=StandardRule.SHORT_NAME_UNIQUE, effect="abort"
            )

    def test_a_defect_with_its_rule_is_recorded(self) -> None:
        entry = SkipLog().record(
            "/P/X",
            "TAG",
            "reason",
            category=SkipCategory.EXPORT_DEFECT,
            rule=StandardRule.SHORT_NAME_UNIQUE,
            effect="abort",
        )
        assert (entry.category, entry.rule) == (SkipCategory.EXPORT_DEFECT, StandardRule.SHORT_NAME_UNIQUE)

    def test_a_category_that_is_not_the_enum_raises(self) -> None:
        with pytest.raises(TypeError):
            SkipLog().record("/P/X", "TAG", "reason", category="not-supported", effect="abort")  # type: ignore[arg-type]

    def test_a_skip_reason_applies_the_same_rule(self) -> None:
        with pytest.raises(ValueError):
            SkipReason("text", SkipCategory.EXPORT_DEFECT)
        with pytest.raises(ValueError):
            SkipReason("text", SkipCategory.OUTSIDE_FILE, StandardRule.INSTANCE_REF_PATH)
        SkipReason("text", SkipCategory.EXPORT_DEFECT, StandardRule.INSTANCE_REF_PATH)

    def test_record_reason_records_the_reason_whole(self) -> None:
        log = SkipLog()
        reason = SkipReason("text", SkipCategory.EXPORT_DEFECT, StandardRule.INSTANCE_REF_PATH)
        entry = log.record_reason("/P/X", "TAG", reason, prefix="inner end: ", effect="abort")
        assert (entry.reason, entry.category, entry.rule) == (
            "inner end: text",
            SkipCategory.EXPORT_DEFECT,
            StandardRule.INSTANCE_REF_PATH,
        )
        assert log.first_at("/P/X") is entry


class TestFirstAt:
    def test_the_first_entry_at_a_path_wins(self) -> None:
        log = SkipLog()
        first = log.record("/P/X", "TAG", "first", category=SkipCategory.OUTSIDE_FILE, effect="abort")
        log.record("/P/X", "TAG", "second", category=SkipCategory.NOT_SUPPORTED, effect="abort")
        assert log.first_at("/P/X") is first

    def test_a_path_nothing_was_recorded_at_answers_none(self) -> None:
        log = SkipLog()
        log.record("/P/X", "TAG", "reason", category=SkipCategory.NOT_SUPPORTED, effect="abort")
        assert log.first_at("/P/Y") is None

    def test_the_index_takes_no_part_in_equality(self) -> None:
        """Equal entries, different indexes: a log built from its entries has indexed nothing."""
        filled = SkipLog()
        entry = filled.record("/P/X", "TAG", "reason", category=SkipCategory.NOT_SUPPORTED, effect="abort")
        built = SkipLog(entries=[entry])
        assert built.first_at("/P/X") is None and filled.first_at("/P/X") is entry
        assert built == filled


class TestChains:
    def test_record_chained_copies_the_roots_category_and_rule(self) -> None:
        log = SkipLog()
        root = log.record(
            "/P/C/conn", "ASSEMBLY-SW-CONNECTOR", "root", category=SkipCategory.EXPORT_DEFECT,
            rule=StandardRule.ONE_CONNECTOR_PER_PAIR, effect="abort",
        )  # fmt: skip
        chained = log.record_chained("/P/C/x", "TAG", "chain-skipped: root", root=root)
        assert (chained.category, chained.rule, chained.reason) == (
            SkipCategory.EXPORT_DEFECT,
            StandardRule.ONE_CONNECTOR_PER_PAIR,
            "chain-skipped: root",
        )

    def test_record_chained_to_inherits_from_an_entry_at_the_cause(self) -> None:
        log = SkipLog()
        log.record("/P/Cause", "TAG", "root", category=SkipCategory.OUTSIDE_FILE, effect="abort")
        entry = record_chained_to(log, frozenset({"/P/Cause"}), "/P/X", "TAG", "reason", cause_path="/P/Cause")
        assert (entry.category, entry.rule) == (SkipCategory.OUTSIDE_FILE, None)

    def test_record_chained_to_an_undeclared_cause_is_outside_the_file(self) -> None:
        log = SkipLog()
        entry = record_chained_to(log, frozenset({"/P/Other"}), "/P/X", "TAG", "reason", cause_path="/P/Cause")
        assert (entry.category, entry.rule) == (SkipCategory.OUTSIDE_FILE, None)

    def test_record_chained_to_a_declared_cause_with_no_entry_is_not_supported(self) -> None:
        log = SkipLog()
        entry = record_chained_to(log, frozenset({"/P/Cause"}), "/P/X", "TAG", "reason", cause_path="/P/Cause")
        assert (entry.category, entry.rule) == (SkipCategory.NOT_SUPPORTED, None)

    def test_the_chained_entry_is_indexed_like_any_other(self) -> None:
        log = SkipLog()
        entry = record_chained_to(log, frozenset(), "/P/X", "TAG", "reason", cause_path="/P/Cause")
        assert log.first_at("/P/X") is entry


# ---------------------------------------------------------------------------
# The release a file declares, and whether it is variant-rich
# ---------------------------------------------------------------------------

_NO_ATTRIBUTE = object()


def _write_arxml(tmp_path: Path, schema_location: object, body: str = "") -> Path:
    attribute = "" if schema_location is _NO_ATTRIBUTE else f' xsi:schemaLocation="{schema_location}"'
    text = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<AUTOSAR xmlns="{NAMESPACE}" xmlns:xsi="{XSI_NAMESPACE}"{attribute}>\n'
        "  <AR-PACKAGES><AR-PACKAGE><SHORT-NAME>Pkg</SHORT-NAME>"
        f"{body}</AR-PACKAGE></AR-PACKAGES>\n"
        "</AUTOSAR>\n"
    )
    path = tmp_path / "input.arxml"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


#: The ``xsi:schemaLocation`` values:
#: ``(id, attribute or _NO_ATTRIBUTE, declared_schema, declared_release)``.
SCHEMA_LOCATIONS = [
    ("4.2.2", f"{NAMESPACE} AUTOSAR_4-2-2.xsd", "AUTOSAR_4-2-2.xsd", ArxmlVersion.V4_2_2),
    ("4.3.0", f"{NAMESPACE} AUTOSAR_4-3-0.xsd", "AUTOSAR_4-3-0.xsd", ArxmlVersion.V4_3_0),
    ("upper-case-4.3.0", f"{NAMESPACE} AUTOSAR_4-3-0.XSD", "AUTOSAR_4-3-0.XSD", ArxmlVersion.V4_3_0),
    ("with-a-directory", f"{NAMESPACE} schemas/AUTOSAR_4-2-2.xsd", "AUTOSAR_4-2-2.xsd", ArxmlVersion.V4_2_2),
    ("later-release", f"{NAMESPACE} AUTOSAR_00051.xsd", "AUTOSAR_00051.xsd", None),
    ("pair-without-the-autosar-namespace", "http://example.com/other AUTOSAR_4-2-2.xsd", None, None),
    (
        "autosar-pair-second",
        f"http://example.com/other other.xsd {NAMESPACE} AUTOSAR_4-3-0.xsd",
        "AUTOSAR_4-3-0.xsd",
        ArxmlVersion.V4_3_0,
    ),
    ("sole-token", "AUTOSAR_4-3-0.xsd", "AUTOSAR_4-3-0.xsd", ArxmlVersion.V4_3_0),
    ("empty-attribute", "", None, None),
    ("no-attribute", _NO_ATTRIBUTE, None, None),
]


class TestTheDeclaredRelease:
    @pytest.mark.parametrize(
        ("schema_location", "declared_schema", "declared_release"),
        [row[1:] for row in SCHEMA_LOCATIONS],
        ids=[row[0] for row in SCHEMA_LOCATIONS],
    )
    def test_the_reader_reads_what_the_file_declares(
        self,
        tmp_path: Path,
        schema_location: object,
        declared_schema: str | None,
        declared_release: ArxmlVersion | None,
    ) -> None:
        model = read_arxml(str(_write_arxml(tmp_path, schema_location)))
        assert model.declared_schema == declared_schema
        assert model.declared_release == declared_release

    @pytest.mark.parametrize(
        "schema_location", [row[1] for row in SCHEMA_LOCATIONS], ids=[row[0] for row in SCHEMA_LOCATIONS]
    )
    def test_the_reading_equals_the_xsd_gates(self, tmp_path: Path, schema_location: object) -> None:
        """The reader's label and ``arxml_validation``'s reading agree on every row of the table.

        Both call ``arxml_version.schema_filename_from_location``, each on the
        attribute its own parser returns (``ElementTree`` here, ``lxml`` in the
        XSD gate): this holds that the two parsers hand it the same value.
        """
        path = _write_arxml(tmp_path, schema_location)
        assert read_arxml(str(path)).declared_schema == _declared_schema_filename(etree.parse(str(path)))

    def test_a_file_without_packages_still_carries_its_label(self, tmp_path: Path) -> None:
        path = tmp_path / "empty.arxml"
        path.write_text(
            f'<AUTOSAR xmlns="{NAMESPACE}" xmlns:xsi="{XSI_NAMESPACE}" '
            f'xsi:schemaLocation="{NAMESPACE} AUTOSAR_4-2-2.xsd"/>\n',
            encoding="utf-8",
            newline="\n",
        )
        assert read_arxml(str(path)).declared_release == ArxmlVersion.V4_2_2


class TestVariantRich:
    def test_a_file_without_a_variation_point_is_not_variant_rich(self, tmp_path: Path) -> None:
        model = read_arxml(str(_write_arxml(tmp_path, f"{NAMESPACE} AUTOSAR_4-2-2.xsd")))
        assert model.variant_rich is False

    def test_a_file_carrying_one_variation_point_is_variant_rich(self, tmp_path: Path) -> None:
        body = (
            "<ELEMENTS><APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>Swc</SHORT-NAME>"
            "<VARIATION-POINT><SHORT-LABEL>vp</SHORT-LABEL></VARIATION-POINT>"
            "</APPLICATION-SW-COMPONENT-TYPE></ELEMENTS>"
        )
        model = read_arxml(str(_write_arxml(tmp_path, f"{NAMESPACE} AUTOSAR_4-2-2.xsd", body)))
        assert model.variant_rich is True

    def test_a_variation_point_outside_the_autosar_namespace_does_not_count(self, tmp_path: Path) -> None:
        body = '<VARIATION-POINT xmlns="http://example.com/other"/>'
        model = read_arxml(str(_write_arxml(tmp_path, f"{NAMESPACE} AUTOSAR_4-2-2.xsd", body)))
        assert model.variant_rich is False


class TestCite:
    def test_the_citation_names_the_files_release(self) -> None:
        assert cite(StandardRule.INSTANCE_REF_CONTEXT, ArxmlVersion.V4_2_2) == "R4.2.2 [constr_2530]"
        assert cite(StandardRule.INSTANCE_REF_PATH, ArxmlVersion.V4_3_0) == "R4.3.0 [TPS_GST_00162]"

    def test_the_one_value_that_is_not_an_id_is_cited_the_same_way(self) -> None:
        assert cite(StandardRule.C_IDENTIFIER_FORM, ArxmlVersion.V4_2_2) == "R4.2.2 [GST primitive CIdentifier]"

    def test_no_release_swcraft_writes_is_cited_from_the_fallback(self) -> None:
        assert FALLBACK_JUDGING_RELEASE == ArxmlVersion.V4_3_0
        assert cite(StandardRule.SHORT_NAME_UNIQUE, None) == "R4.3.0 [constr_2508]"


# ---------------------------------------------------------------------------
# The reader's sites: one family in section 1, the rest SWCraft's
# ---------------------------------------------------------------------------

_FOREIGN = "http://example.com/other"


def _read_minimal(tmp_path: Path, mutate) -> list[SkipEntry]:
    """Read ``minimal_swc.arxml`` after *mutate(root, behaviour)*; its skip entries."""
    tree = etree.parse(str(MINIMAL_SWC))
    root = tree.getroot()
    mutate(root, next(root.iter(f"{NS}SWC-INTERNAL-BEHAVIOR")))
    path = tmp_path / "source.arxml"
    path.write_bytes(etree.tostring(tree, xml_declaration=True, encoding="UTF-8"))
    return list(read_arxml(str(path)).skip_log)


def _add_duplicate_runnable(behaviour: etree._Element, *, variation_point: bool) -> None:
    """A second runnable of the fixture runnable's name; optionally carrying the file's one VARIATION-POINT."""
    point = "<VARIATION-POINT><SHORT-LABEL>vp</SHORT-LABEL></VARIATION-POINT>" if variation_point else ""
    add_xml(
        behaviour.find(f"{NS}RUNNABLES"),
        f"<RUNNABLE-ENTITY><SHORT-NAME>{RUNNABLE.rsplit('/', 1)[1]}</SHORT-NAME>{point}</RUNNABLE-ENTITY>",
    )


def _duplicate_entry(entries: list[SkipEntry]) -> SkipEntry:
    (entry,) = [entry for entry in entries if entry.reason.startswith("duplicate full AUTOSAR path")]
    assert (entry.path, entry.tag) == (RUNNABLE, "RUNNABLE-ENTITY")
    return entry


class TestDuplicateNameReason:
    def test_a_file_without_variation_points_breaks_the_unique_short_name_rule(self) -> None:
        reason = duplicate_name_reason("two of one name", variant_rich=False)
        assert (reason.text, reason.category, reason.rule) == (
            "two of one name",
            SkipCategory.EXPORT_DEFECT,
            StandardRule.SHORT_NAME_UNIQUE,
        )

    def test_a_variant_rich_file_is_swcrafts_and_says_why(self) -> None:
        reason = duplicate_name_reason("two of one name", variant_rich=True)
        assert (reason.text, reason.category, reason.rule) == (
            f"two of one name {VARIANT_RICH_DUPLICATE_CLAUSE}",
            SkipCategory.NOT_SUPPORTED,
            None,
        )
        assert "[" not in reason.text, "a section-2 line carries no citation in its sentence"


class TestTheReadersSites:
    """At the reader: the duplicate full path is ``[constr_2508]``, every other site is SWCraft's."""

    def test_a_duplicate_full_path_in_a_file_without_variation_points_is_an_export_defect(self, tmp_path: Path) -> None:
        entry = _duplicate_entry(
            _read_minimal(tmp_path, lambda root, b: _add_duplicate_runnable(b, variation_point=False))
        )
        assert (entry.category, entry.rule) == (SkipCategory.EXPORT_DEFECT, StandardRule.SHORT_NAME_UNIQUE)
        assert entry.reason == (
            "duplicate full AUTOSAR path (already indexed as 'RUNNABLE-ENTITY') -- malformed export, "
            "this declaration is dropped"
        )

    def test_the_same_duplicate_in_a_variant_rich_file_is_not_supported(self, tmp_path: Path) -> None:
        entry = _duplicate_entry(
            _read_minimal(tmp_path, lambda root, b: _add_duplicate_runnable(b, variation_point=True))
        )
        assert (entry.category, entry.rule) == (SkipCategory.NOT_SUPPORTED, None)
        assert entry.reason == (
            "duplicate full AUTOSAR path (already indexed as 'RUNNABLE-ENTITY') -- this declaration is dropped "
            f"{VARIANT_RICH_DUPLICATE_CLAUSE}"
        )

    def test_an_element_outside_the_autosar_namespace_stays_not_supported(self, tmp_path: Path) -> None:
        def mutate(root: etree._Element, behaviour: etree._Element) -> None:
            behaviour.append(etree.Element(f"{{{_FOREIGN}}}Vendor"))

        entries = _read_minimal(tmp_path, mutate)
        (entry,) = [entry for entry in entries if entry.tag == f"{{{_FOREIGN}}}Vendor"]
        assert (entry.category, entry.rule) == (SkipCategory.NOT_SUPPORTED, None)

    def test_an_unrecognized_element_tag_stays_not_supported(self, tmp_path: Path) -> None:
        def mutate(root: etree._Element, behaviour: etree._Element) -> None:
            add_xml(
                next(root.iter(f"{NS}ELEMENTS")),
                "<SENSOR-ACTUATOR-SW-COMPONENT-TYPE><SHORT-NAME>Sensor</SHORT-NAME></SENSOR-ACTUATOR-SW-COMPONENT-TYPE>",
            )

        entries = _read_minimal(tmp_path, mutate)
        (entry,) = [entry for entry in entries if entry.tag == "SENSOR-ACTUATOR-SW-COMPONENT-TYPE"]
        assert entry.reason == "unrecognized element tag inside ELEMENTS"
        assert (entry.category, entry.rule) == (SkipCategory.NOT_SUPPORTED, None)

    def test_an_unread_behaviour_child_stays_not_supported(self, tmp_path: Path) -> None:
        def mutate(root: etree._Element, behaviour: etree._Element) -> None:
            add_xml(
                behaviour,
                "<PER-INSTANCE-PARAMETERS><PARAMETER-DATA-PROTOTYPE><SHORT-NAME>Parameter</SHORT-NAME>"
                "</PARAMETER-DATA-PROTOTYPE></PER-INSTANCE-PARAMETERS>",
            )

        entries = _read_minimal(tmp_path, mutate)
        (entry,) = [entry for entry in entries if entry.tag == "PARAMETER-DATA-PROTOTYPE"]
        assert entry.path == f"{BEHAVIOUR}/Parameter"
        assert (entry.category, entry.rule) == (SkipCategory.NOT_SUPPORTED, None)


# ---------------------------------------------------------------------------
# The type, interface and component mappers: the declared / outside-the-file
# splits, the duplicate names, and the cited mapper defects
# ---------------------------------------------------------------------------


def _declared_elsewhere_by_the_reader(model: ImportModel, path: str) -> None:
    """*path* declared in the file under a kind the reader reports and does not hand on."""
    model.skip_log.record(
        path,
        "UNKNOWN-PORT-PROTOTYPE",
        "unrecognized port kind inside PORTS",
        category=CATEGORY_NOT_SUPPORTED,
        effect="abort",
    )


class TestAnAccessOrEventWhosePortIsNoPortOfItsComponent:
    """``port_by_path`` holds every raw port, so the split is by where the reference points."""

    @pytest.mark.parametrize("subject", ["access", "event"])
    def test_a_port_under_its_component_declared_nowhere_is_outside_the_file(self, subject: str) -> None:
        port_ref = f"{SWC_PATH}/pGhost"
        model, path = self._model(subject, port_ref)
        entry = one_swc_skip(model, path)
        assert (entry.category, entry.rule) == (SkipCategory.OUTSIDE_FILE, None)
        assert entry.reason == f"port 'pGhost' is not declared on SWC 'Ctrl' (reference {port_ref})"

    @pytest.mark.parametrize("subject", ["access", "event"])
    def test_a_port_under_another_parent_breaks_the_context_rule(self, subject: str) -> None:
        port_ref = "/Acme/Components/Other/pSig"
        model, path = self._model(subject, port_ref)
        entry = one_swc_skip(model, path)
        assert (entry.category, entry.rule) == (SkipCategory.EXPORT_DEFECT, StandardRule.INSTANCE_REF_CONTEXT)
        noun = "writes access" if subject == "access" else "operation event"
        assert entry.reason == (
            f"{noun} names the port {port_ref}, which is not a port of its own SWC 'Ctrl' ({SWC_PATH})"
        )

    @pytest.mark.parametrize("subject", ["access", "event"])
    def test_a_port_under_its_component_the_reader_did_not_hand_on_is_swcrafts(self, subject: str) -> None:
        port_ref = f"{SWC_PATH}/pOdd"
        model, path = self._model(subject, port_ref)
        _declared_elsewhere_by_the_reader(model, port_ref)
        entry = one_swc_skip(model, path)
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert entry.reason == f"port 'pOdd' is declared on SWC 'Ctrl' but was not imported (reference {port_ref})"

    @staticmethod
    def _model(subject: str, port_ref: str) -> tuple[ImportModel, str]:
        if subject == "access":
            access = write_access(port_ref)
            return swc_model(runnables=[runnable(accesses=[access])]), access.path
        event = operation_event(port_ref)
        return swc_model(runnables=[runnable()], events=[event]), event.path


class TestAPortWhoseInterfaceDidNotResolve:
    """The port-interface split, ``import component``'s half: no policy is passed."""

    def test_an_interface_the_file_declares_nowhere_is_outside_the_file(self) -> None:
        port = SwcPortInfo(
            path=f"{SWC_PATH}/rSig", name="rSig", kind="R-PORT-PROTOTYPE", interface_ref="/Vendor/ISig", description=""
        )
        entry = one_swc_skip(swc_model(ports=[port]), port.path)
        assert (entry.category, entry.rule) == (SkipCategory.OUTSIDE_FILE, None)
        assert entry.reason == "unresolved reference /Vendor/ISig (the file declares no interface at that path)"

    def test_a_declared_interface_swcraft_skipped_is_the_chain_half(self) -> None:
        port = SwcPortInfo(
            path=f"{SWC_PATH}/rMode",
            name="rMode",
            kind="R-PORT-PROTOTYPE",
            interface_ref="/Acme/IMode",
            description="",
        )
        model = swc_model(ports=[port])
        model.skip_log.record(
            "/Acme/IMode",
            "MODE-SWITCH-INTERFACE",
            "unrecognized element tag inside ELEMENTS",
            category=CATEGORY_NOT_SUPPORTED,
            effect="abort",
        )
        entry = one_swc_skip(model, port.path)
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert entry.reason == "unresolved reference /Acme/IMode (interface was skipped)"


def _com_spec_entry(model: ImportModel, decisions) -> SkipEntry:
    unresolved = UnresolvedReferences(model, decisions)
    forms: list = []
    data_types, registry, _ = map_data_types(model, merges=decisions, unresolved=unresolved, elements=forms)
    _interfaces, skips = map_interfaces(
        ExportDecisions(model, merges=decisions, unresolved=unresolved), registry, data_types, elements=forms
    )
    (entry,) = [entry for entry in skips if entry.path.endswith("/REQUIRED-COM-SPECS") and entry.tag == "INIT-VALUE"]
    return entry


def _cause_of(entry: SkipEntry) -> str:
    """The parenthesis after *"mapped no data element under that path"*."""
    return entry.reason.split("under that path (", 1)[1].split("), so there is no data element", 1)[0]


class TestAnUnreadPortComSpecInitNamesOneCause:
    """The COM-spec init split: each half its own sentence, and SWCraft's halves stay section 2."""

    def test_a_conflicting_interface_is_swcrafts(self) -> None:
        model = com_spec_model(
            trees={"TreeA": "alpha", "TreeB": "beta"},
            port_interface="/Acme/TreeB/ISig",
            element_ref="/Acme/TreeB/ISig/beta",
        )
        entry = _com_spec_entry(model, decide_merges(model))
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert _cause_of(entry) == (
            "its interface '/Acme/TreeB/ISig' is one of several conflicting declarations of one name, "
            "none of which was imported"
        )

    def test_an_interface_the_selection_left_out_is_swcrafts(self) -> None:
        model = com_spec_model(
            trees={"TreeA": "alpha", "TreeB": "beta"},
            port_interface="/Acme/TreeB/ISig",
            element_ref="/Acme/TreeB/ISig/beta",
        )
        decisions = narrow_to_selection(
            decide_merges(model), selected=frozenset({"/Acme/TreeA/ISig", SWC_PATH}), reached=frozenset()
        )
        entry = _com_spec_entry(model, decisions)
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert _cause_of(entry) == "its interface '/Acme/TreeB/ISig' is a declaration the package selection left out"

    def test_a_merged_groups_other_member_is_swcrafts(self) -> None:
        model = com_spec_model(
            trees={"TreeA": "sig", "TreeB": "sig"},
            port_interface="/Acme/TreeB/ISig",
            element_ref="/Acme/TreeB/ISig/sig",
        )
        entry = _com_spec_entry(model, decide_merges(model))
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert _cause_of(entry) == (
            "its interface '/Acme/TreeB/ISig' was merged with another declaration of the same name and the "
            "element was mapped under that one"
        )

    def test_an_imported_interface_without_that_element_is_swcrafts(self) -> None:
        model = com_spec_model(
            trees={"TreeA": "sig"}, port_interface="/Acme/TreeA/ISig", element_ref="/Acme/TreeA/ISig/ghost"
        )
        entry = _com_spec_entry(model, decide_merges(model))
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert _cause_of(entry) == (
            "its interface '/Acme/TreeA/ISig' was imported and declares no data element of that name"
        )

    def test_without_a_policy_an_undeclared_interface_is_outside_the_file(self) -> None:
        model = com_spec_model(trees={}, port_interface="/Vendor/ISig", element_ref="/Vendor/ISig/value")
        forms: list = []
        data_types, registry, _ = map_data_types(model, elements=forms)
        _interfaces, skips = map_interfaces(ExportDecisions(model), registry, data_types, elements=forms)
        (entry,) = [
            entry for entry in skips if entry.path.endswith("/REQUIRED-COM-SPECS") and entry.tag == "INIT-VALUE"
        ]
        assert (entry.category, entry.rule) == (SkipCategory.OUTSIDE_FILE, None)
        assert _cause_of(entry) == "the file declares no interface at '/Vendor/ISig'"


class TestADuplicateNameUnderOneParent:
    """``[constr_2508]`` for a duplicate port or runnable, unless the file is variant-rich."""

    @staticmethod
    def _ports() -> list[SwcPortInfo]:
        return [
            SwcPortInfo(
                path=f"{SWC_PATH}/pSig", name="pSig", kind="P-PORT-PROTOTYPE", interface_ref=None, description=""
            )
            for _ in range(2)
        ]

    @pytest.mark.parametrize("variant_rich", [False, True])
    def test_a_duplicate_port_on_a_component(self, variant_rich: bool) -> None:
        _swcs, skips = map_swcs(
            ExportDecisions(swc_model(ports=self._ports(), variant_rich=variant_rich)),
            MappedInterfaces([], SkipLog()),
            port_inits={},
            variable_types={},
        )
        (entry,) = [entry for entry in skips if entry.reason.startswith("duplicate port name")]
        assert_duplicate_under_one_parent(entry, "duplicate port name 'pSig' on SWC 'Ctrl'", variant_rich=variant_rich)

    @pytest.mark.parametrize("variant_rich", [False, True])
    @pytest.mark.parametrize("owner", ["component", "composition"])
    def test_map_ports_reads_the_scopes_variant_rich(self, owner: str, variant_rich: bool) -> None:
        """The scope's ``variant_rich`` decides the duplicate-name line, in both shapes its callers build.

        ``component`` is the scope ``map_swcs`` builds per component, ``composition`` the one
        ``map_compositions`` builds per composition (its own field, its report interfaces, no
        interfaces by name).
        """
        skip_log = SkipLog()
        component = owner == "component"
        map_ports(
            PortScope(
                owner_name="Outer",
                interface_path_to_name={},
                skip_log=skip_log,
                unresolved=None,
                variant_rich=variant_rich,
                declared=frozenset(),
                chain_logs=(),
                field_id="swc.port.interface" if component else "compositions.composition_port.interface",
                interface_by_name={} if component else None,
                report_interfaces=None if component else {},
                port_inits={},
            ),
            self._ports(),
        )
        (entry,) = [entry for entry in skip_log if entry.reason.startswith("duplicate port name")]
        assert_duplicate_under_one_parent(entry, "duplicate port name 'pSig' on SWC 'Outer'", variant_rich=variant_rich)

    @pytest.mark.parametrize("variant_rich", [False, True])
    def test_a_duplicate_runnable(self, variant_rich: bool) -> None:
        model = swc_model(runnables=[runnable(), runnable()], variant_rich=variant_rich)
        _swcs, skips = map_swcs(
            ExportDecisions(model), MappedInterfaces([], SkipLog()), port_inits={}, variable_types={}
        )
        (entry,) = [entry for entry in skips if entry.tag == "RUNNABLE-ENTITY"]
        assert_duplicate_under_one_parent(
            entry, "duplicate runnable name 'Run' on SWC 'Ctrl'", variant_rich=variant_rich
        )


class TestAPortWithNoInterfaceReferenceStaysSwcrafts:
    """Section 2, with the reason the standard gives, and no citation (section 2 carries none).

    The standardized schema leaves the reference's minimum multiplicity
    unenforced so that a file may carry partial information
    (``[TPS_GST_00057]``), so the file breaks no rule.
    """

    REASON = (
        "port has no interface reference -- the standard lets a file leave it out (partial information), "
        "and SWCraft cannot import a port without an interface"
    )

    @pytest.mark.parametrize("kind", ["P-PORT-PROTOTYPE", "R-PORT-PROTOTYPE"])
    def test_a_port_with_no_interface_reference(self, kind: str) -> None:
        port = SwcPortInfo(path=f"{SWC_PATH}/pSig", name="pSig", kind=kind, interface_ref=None, description="")
        entry = one_swc_skip(swc_model(ports=[port]), port.path)
        assert entry.reason == self.REASON
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)


def _gear_enum(model: ImportModel) -> None:
    """``Gear``, an application enumeration of the two literals ``DRIVE`` = 1 and ``REVERSE`` = 2."""
    model.compu_methods.append(
        CompuMethodInfo(
            path="/Pkg/CompuMethods/Gear_CompuMethod",
            name="Gear_CompuMethod",
            category="TEXTTABLE",
            scales=[CompuScaleInfo(value=1, literal="DRIVE"), CompuScaleInfo(value=2, literal="REVERSE")],
            description="",
        )
    )
    model.app_primitive_data_types.append(
        AppPrimitiveDataTypeInfo(
            path="/Pkg/AppTypes/Gear",
            name="Gear",
            compu_method_ref="/Pkg/CompuMethods/Gear_CompuMethod",
            description="",
        )
    )


class TestAnEnumInitThatMatchesNoLiteralIsCited:
    """``[constr_1221]`` asks an enumeration's initial value to match one of its literals.

    A number one single scale of the file's table names is read as that literal. A prototype's own value
    given as a number no scale names is section 1 (``[constr_1221]``); a member given as such a number is
    SWCraft's own line (section 2); the two-literals case is never asked of the mapper.
    """

    @staticmethod
    def _init_entry(model: ImportModel) -> SkipEntry:
        init, skips = _one_init(model)
        assert init is None
        (entry,) = list(skips)
        assert (entry.path, entry.tag) == ("/Pkg/Interfaces/IValue/value", "INIT-VALUE")
        return entry

    def test_the_elements_own_init(self) -> None:
        model = _model_with_types()
        _gear_enum(model)
        _with_interface(model, type_ref="/Pkg/AppTypes/Gear", init_ref="/Pkg/Constants/SR_IValue_value_Init")
        _constant(model, ConstantScalar(value=7))
        entry = self._init_entry(model)
        assert entry.reason == (
            "the init value is not carried: not an application value whose text names one scale of its "
            "enumeration, nor a number its table reads as one (1 leaf)"
        )
        assert (entry.category, entry.rule) == (
            CATEGORY_EXPORT_DEFECT,
            StandardRule.APPLICATION_VALUE_FOR_AN_APPLICATION_PRIMITIVE,
        )

    def test_an_enum_nested_in_a_records_field(self) -> None:
        model = _model_with_types()
        _gear_enum(model)
        model.app_record_data_types.append(
            AppRecordDataTypeInfo(
                path="/Pkg/AppTypes/GearState",
                name="GearState",
                elements=[RecordElementInfo(name="gear", type_ref="/Pkg/AppTypes/Gear")],
                description="",
            )
        )
        _with_interface(model, type_ref="/Pkg/AppTypes/GearState", init_ref="/Pkg/Constants/SR_IValue_value_Init")
        _constant(model, ConstantRecord(fields=[ConstantRecordField(label=None, value=ConstantScalar(value=7))]))
        entry = self._init_entry(model)
        assert entry.reason == (
            "the init value is not carried: an enumeration member given as a number, which no one single-point "
            "scale of a whole table without a SYMBOL names (1 leaf)"
        )
        assert (entry.category, entry.rule) == (SkipCategory.NOT_SUPPORTED, None)

    def test_two_literals_of_the_value_are_never_asked(self) -> None:
        """Two literals of the value are never asked, so the line is SWCraft's.

        No ARXML route reaches it (``texttable_defect`` refuses the table first), so asked directly: the mapper reads no
        number as a literal (only the walk reads one, through the file's table), so the ambiguity is not met."""
        ambiguous = EnumDataType(
            name="Gear",
            kind="enum",
            literals=[EnumLiteral(name="DRIVE", value=1), EnumLiteral(name="FORWARD", value=1)],
        )
        mapped, reason = _map_init_value(
            ConstantScalar(value=1), "Gear", DataDescription.last_declared([ambiguous]), "init", application=True
        )
        assert mapped is None
        assert reason == SkipReason(
            "init: enum type 'Gear' takes the name of one of its literals, and SWCraft reads the number 1 as a "
            "literal only through the file's own table",
            SkipCategory.NOT_SUPPORTED,
        )


_BASE_REF = "/Pkg/Base/float32"


def _base_typed_everywhere() -> ImportModel:
    """``_a_base_type_named_where_an_implementation_type_belongs``, plus an operation argument and a port.

    The base type is named by a data element (``/Pkg/If/IRaw``), a record
    field (``/Pkg/App/Rec``), an array element (``/Pkg/App/Arr``), a
    ``TYPE_REFERENCE``'s ``IMPLEMENTATION-DATA-TYPE-REF`` (``/Pkg/Types/Ref``)
    and here an argument (``/Pkg/If/ICall``); ``/Pkg/Swc/Ctrl`` requires
    ``IRaw``.
    """
    model = _a_base_type_named_where_an_implementation_type_belongs()
    model.cs_interfaces.append(
        CSInterfaceInfo(
            path="/Pkg/If/ICall",
            name="ICall",
            description="",
            operations=[
                CSOperationInfo(name="Op", arguments=[CSArgumentInfo(name="a", type_ref=_BASE_REF, direction="IN")])
            ],
        )
    )
    model.swcs.append(
        SwcInfo(
            path="/Pkg/Swc/Ctrl",
            name="Ctrl",
            description="",
            ports=[
                SwcPortInfo(
                    path="/Pkg/Swc/Ctrl/rRaw",
                    name="rRaw",
                    kind="R-PORT-PROTOTYPE",
                    interface_ref="/Pkg/If/IRaw",
                    description="",
                )
            ],
            runnables=[],
            events=[],
        )
    )
    for path in ("/Pkg/If/IRaw", "/Pkg/If/ICall", "/Pkg/Swc/Ctrl"):
        model.path_index[path] = raw_element(path)
    return model


class TestADataPrototypeTypedByABaseTypeIsCited:
    """``[TPS_GST_00020]`` -- a reference names its destination type, and a SW-BASE-TYPE is none of them.

    ``AutosarDataPrototype.type`` is an ``AutosarDataType``,
    ``ApplicationCompositeElementDataPrototype.type`` an ``ApplicationDataType``
    and ``SwDataDefProps.implementationDataType`` an ``ImplementationDataType``
    (the class tables, both releases); a ``SwBaseType`` is none of the three.
    """

    DATA_PROTOTYPE = (
        f"references the SW-BASE-TYPE {_BASE_REF} directly -- a data prototype's type is an AutosarDataType "
        "(an application or implementation data type), which a SW-BASE-TYPE is not"
    )

    @staticmethod
    def _mapped() -> tuple[ImportModel, SkipLog, SkipLog]:
        model = _base_typed_everywhere()
        forms: list = []
        data_types, registry, type_skips = map_data_types(model, elements=forms)
        _interfaces, iface_skips = map_interfaces(ExportDecisions(model), registry, data_types, elements=forms)
        return model, type_skips, iface_skips

    @pytest.mark.parametrize(
        ("path", "subject"),
        [("/Pkg/If/IRaw", "data element 'raw'"), ("/Pkg/If/ICall", "operation 'Op' argument 'a'")],
        ids=["data-element", "argument"],
    )
    def test_a_data_element_or_an_argument(self, path: str, subject: str) -> None:
        _model, _type_skips, iface_skips = self._mapped()
        entry = iface_skips.first_at(path)
        assert entry is not None
        assert entry.reason == f"{subject}: {self.DATA_PROTOTYPE}"
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.REFERENCE_DESTINATION_TYPE)

    @pytest.mark.parametrize(
        ("path", "reason"),
        [
            (
                "/Pkg/App/Rec",
                f"field 'x' is typed by the SW-BASE-TYPE {_BASE_REF} directly -- a record element's type is an "
                "ApplicationDataType, which a SW-BASE-TYPE is not",
            ),
            (
                "/Pkg/App/Arr",
                f"element typed by the SW-BASE-TYPE {_BASE_REF} directly -- an array element's type is an "
                "ApplicationDataType, which a SW-BASE-TYPE is not",
            ),
            (
                "/Pkg/Types/Ref",
                f"TYPE_REFERENCE names the SW-BASE-TYPE {_BASE_REF}; a reference type rests on an implementation "
                "data type, never on a base type",
            ),
        ],
        ids=["record-field", "array-element", "implementation-type-reference"],
    )
    def test_a_record_field_an_array_element_and_an_implementation_reference(self, path: str, reason: str) -> None:
        _model, type_skips, _iface_skips = self._mapped()
        entry = type_skips.first_at(path)
        assert entry is not None
        assert entry.reason == reason
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.REFERENCE_DESTINATION_TYPE)

    def test_the_port_on_the_skipped_interface_carries_the_rule(self) -> None:
        model, _type_skips, iface_skips = self._mapped()
        forms: list = []
        data_types, registry, _ = map_data_types(model, elements=forms)
        interfaces, iface_skips = map_interfaces(ExportDecisions(model), registry, data_types, elements=forms)
        _swcs, swc_skips = map_swcs(
            ExportDecisions(model), MappedInterfaces(interfaces, iface_skips), port_inits={}, variable_types={}
        )
        entry = swc_skips.first_at("/Pkg/Swc/Ctrl/rRaw")
        assert entry is not None
        assert entry.reason == "unresolved reference /Pkg/If/IRaw (interface was skipped)"
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.REFERENCE_DESTINATION_TYPE)


_SHARED_IMPL_REF = "/Pkg/Impl/ProbeShared"


def _composites_typed_by_an_implementation_type(*, same_name_application_type: bool) -> ImportModel:
    """A record field and an array element typed by the IMPLEMENTATION-DATA-TYPE ``ProbeShared``.

    ``ProbeShared`` is a ``VALUE`` implementation type over a base type, so it
    registers in the implementation layer. With *same_name_application_type* an
    APPLICATION-PRIMITIVE-DATA-TYPE of the same name is declared beside it (no
    mapping set pairs the two, so both are kept): the shape in which writing the
    member's *name* would bind it to the application type of that name.
    """
    model = ImportModel(source_path="inline-test")
    model.sw_base_types.append(
        SwBaseTypeInfo(
            path="/Pkg/Base/ProbeOctet",
            name="ProbeOctet",
            size=8,
            encoding="NONE",
            native_declaration="uint8",
            description="",
        )
    )
    model.impl_data_types.append(
        ImplDataTypeInfo(
            path=_SHARED_IMPL_REF,
            name="ProbeShared",
            category="VALUE",
            base_type_ref="/Pkg/Base/ProbeOctet",
            impl_type_ref=None,
            description="",
        )
    )
    if same_name_application_type:
        model.app_primitive_data_types.append(
            AppPrimitiveDataTypeInfo(
                path="/Pkg/App/ProbeShared", name="ProbeShared", compu_method_ref=None, description=""
            )
        )
    model.app_record_data_types.append(
        AppRecordDataTypeInfo(
            path="/Pkg/App/ProbeRec",
            name="ProbeRec",
            elements=[RecordElementInfo(name="x", type_ref=_SHARED_IMPL_REF)],
            description="",
        )
    )
    model.app_array_data_types.append(
        AppArrayDataTypeInfo(
            path="/Pkg/App/ProbeArr",
            name="ProbeArr",
            element_type_ref=_SHARED_IMPL_REF,
            max_number_of_elements=2,
            description="",
        )
    )
    return model


class TestACompositeMemberTypedByAnImplementationTypeIsCited:
    """A record field or an array element typed by an IMPLEMENTATION-DATA-TYPE is refused.

    The sibling of :class:`TestADataPrototypeTypedByABaseTypeIsCited`'s composite
    rows: an ``ApplicationCompositeElementDataPrototype``'s type is an
    ``ApplicationDataType`` (``[TPS_GST_00020]``'s destination type), which an
    ``ImplementationDataType`` is not. The refusal is asked of the path's layer
    (``registry.layer_of``), so it must fire whether or not an application type of
    the implementation type's name exists -- were the member written as
    ``type: ProbeShared`` it would bind to that application type silently.
    """

    @pytest.mark.parametrize("same_name_application_type", [False, True], ids=["alone", "beside-same-name-app"])
    @pytest.mark.parametrize(
        ("path", "tag", "reason"),
        [
            (
                "/Pkg/App/ProbeRec",
                "APPLICATION-RECORD-DATA-TYPE",
                f"field 'x' is typed by the IMPLEMENTATION-DATA-TYPE {_SHARED_IMPL_REF} -- a record element's type "
                "is an ApplicationDataType, which an ImplementationDataType is not",
            ),
            (
                "/Pkg/App/ProbeArr",
                "APPLICATION-ARRAY-DATA-TYPE",
                f"element typed by the IMPLEMENTATION-DATA-TYPE {_SHARED_IMPL_REF} -- an array element's type is "
                "an ApplicationDataType, which an ImplementationDataType is not",
            ),
        ],
        ids=["record-field", "array-element"],
    )
    def test_the_composite_is_skipped_with_the_cited_reason(
        self, path: str, tag: str, reason: str, same_name_application_type: bool
    ) -> None:
        model = _composites_typed_by_an_implementation_type(same_name_application_type=same_name_application_type)

        data_types, _registry, type_skips = map_data_types(model, elements=[])

        entry = type_skips.first_at(path)
        assert entry is not None
        assert (entry.tag, entry.reason) == (tag, reason)
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.REFERENCE_DESTINATION_TYPE)
        assert path.rsplit("/", 1)[-1] not in {dt.name for dt in data_types}

    def test_the_implementation_type_and_its_same_name_application_type_are_still_imported(self) -> None:
        """The refusal is the composite's alone: neither member of the pair is touched by it."""
        data_types, _registry, _type_skips = map_data_types(
            _composites_typed_by_an_implementation_type(same_name_application_type=True), elements=[]
        )

        assert sorted((dt.kind, dt.name) for dt in data_types if dt.name == "ProbeShared") == [
            ("application_type", "ProbeShared"),
            ("value_type", "ProbeShared"),
        ]
