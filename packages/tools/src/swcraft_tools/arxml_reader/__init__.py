"""XML -> ImportModel: the ARXML import reader.

``read_arxml(path)`` parses one ARXML export file with plain ``xml.etree.ElementTree``, never a strict
schema-driven loader: a strict loader raises on the first unknown tag, the opposite of the skip-and-report policy
this importer needs. It produces an ``ImportModel``: every AUTOSAR package visited, every recognized element
indexed by its full AUTOSAR short-name path (``/Pkg/SubPkg/Element``), and a ``SkipLog`` of anything the reader
chose not to index, with a reason. The path index is the foundation of the two-pass reference resolution and of
the type-name normalization policy.

**The reader is AUTOSAR-version-agnostic.** :data:`AR_NS` is ``http://autosar.org/schema/r4.0``, stable across
the AUTOSAR 4.x line: only the XSD filename named in ``xsi:schemaLocation`` changes per release. That attribute is
read once, before the walk, as a **label** (``ImportModel.declared_schema``) the import report's citations name
the file's own release by -- never to choose a code path. A 4.3.0 export is traversed by the same code as a 4.2.2
one; add no version branching without a schema difference to point at, because an element the reader cannot make
sense of already becomes a named :class:`SkipLog` finding, never silence. ``test_arxml_reader.py``'s
``TestReadsA4_3_0LabelledFile`` compares a 4.3.0-labelled fixture's whole ``ImportModel``, skip log included, with
its 4.2.2 twin's. That establishes version-*label* tolerance only: the fixtures are hand-crafted to SWCraft's own
shapes, and the reader has not been verified against a real 4.3.0 export.

The package's modules, in layer order (a module imports only those listed before it; a ``layers`` contract):

- ``number_grammar``: the XSD number grammars and the infinite-limit spellings;
- ``model``: :class:`ImportModel`, its records, the skip log and the tags they name;
- ``reporting``: what the reader reports instead of reading;
- ``type_readers``: the readers of data types, interfaces, constants and value specifications;
- ``component_readers``: the readers of components, compositions, timing and SWCraft's markers;
- ``walk``: :func:`read_arxml`, the package walk and :data:`LIST_READ_FROM_ITS_CONTAINER`.

This facade only re-exports, so a name is patched on the module that looks it up, never here.
"""

from __future__ import annotations

from swcraft_tools.arxml_reader.component_readers import (
    CARRIED_APPLICATION_CATEGORIES,
    DATA_ELEMENT_COM_SPEC_KINDS,
    EXECUTION_TIME_CONSTRAINT,
    MAPPED_PORT_KINDS,
)
from swcraft_tools.arxml_reader.model import (
    ABORT,
    AR_NS,
    FALLBACK_JUDGING_RELEASE,
    REPORT,
    VARIANT_RICH_DUPLICATE_CLAUSE,
    AppArrayDataTypeInfo,
    AppPrimitiveDataTypeInfo,
    AppRecordDataTypeInfo,
    AssemblyConnectorInfo,
    ClientComSpecInfo,
    ComponentPrototypeInfo,
    CompositionInfo,
    CompuMethodInfo,
    CompuRationalScaleInfo,
    CompuScaleInfo,
    ComSpecInfo,
    ConnectorPortRef,
    ConstantArray,
    ConstantRecord,
    ConstantRecordField,
    ConstantScalar,
    ConstantSpecInfo,
    ConstantValue,
    CSArgumentInfo,
    CSInterfaceInfo,
    CSOperationInfo,
    DataConstrInfo,
    DataElementComSpecInfo,
    DataTypeMapInfo,
    DataTypeMappingSetInfo,
    DelegationConnectorInfo,
    DisabledModeInfo,
    ImplDataTypeInfo,
    ImplSubElementInfo,
    ImportModel,
    MultidimensionalTimeInfo,
    PhysLimit,
    PortApiOptionInfo,
    PortComSpecInitInfo,
    RawElement,
    RecordElementInfo,
    ServerComSpecInfo,
    SkipCategory,
    SkipEffect,
    SkipEntry,
    SkipLog,
    SkipReason,
    SRDataElementInfo,
    SRInterfaceInfo,
    StandardRule,
    SwBaseTypeInfo,
    SwcAccessInfo,
    SwcAreaRefInfo,
    SwcEventInfo,
    SwcInfo,
    SwcLocalAccessInfo,
    SwcPortInfo,
    SwcResultPointInfo,
    SwcRunnableInfo,
    SwcTimingInfo,
    SwcVariableInfo,
    TimingConstraintInfo,
    UnitInfo,
    ValueForm,
    blank_short_name,
    cite,
    com_spec_block,
    duplicate_name_reason,
    local_tag,
    not_supported,
    phys_limits,
    source_uuid,
)
from swcraft_tools.arxml_reader.number_grammar import (
    OTHER_LIMIT,
    exact_decimal,
    is_infinite_limit,
    parse_exact_number,
    parse_float_literal,
    parse_int_literal,
    stripped_spelling,
)
from swcraft_tools.arxml_reader.reporting import (
    CARRIED_SW_CALIBRATION_ACCESSES,
    CARRIED_SW_IMPL_POLICIES,
    CLOSED_CHILD_TABLES,
    CONDITIONAL_TABLES,
    UUID_CARRYING_TAGS,
    VARIATION_POINT_READ_OWNERS,
    report_uncarried_uuid,
)
from swcraft_tools.arxml_reader.type_readers import parse_xsd_boolean
from swcraft_tools.arxml_reader.walk import LIST_READ_FROM_ITS_CONTAINER, read_arxml

__all__ = [
    "ABORT",
    "AR_NS",
    "AppArrayDataTypeInfo",
    "AppPrimitiveDataTypeInfo",
    "AppRecordDataTypeInfo",
    "AssemblyConnectorInfo",
    "CARRIED_APPLICATION_CATEGORIES",
    "CARRIED_SW_CALIBRATION_ACCESSES",
    "CARRIED_SW_IMPL_POLICIES",
    "CLOSED_CHILD_TABLES",
    "CONDITIONAL_TABLES",
    "CSArgumentInfo",
    "CSInterfaceInfo",
    "CSOperationInfo",
    "ClientComSpecInfo",
    "ComSpecInfo",
    "ComponentPrototypeInfo",
    "CompositionInfo",
    "CompuMethodInfo",
    "CompuRationalScaleInfo",
    "CompuScaleInfo",
    "ConnectorPortRef",
    "ConstantArray",
    "ConstantRecord",
    "ConstantRecordField",
    "ConstantScalar",
    "ConstantSpecInfo",
    "ConstantValue",
    "DATA_ELEMENT_COM_SPEC_KINDS",
    "DataConstrInfo",
    "DataElementComSpecInfo",
    "DataTypeMapInfo",
    "DataTypeMappingSetInfo",
    "DelegationConnectorInfo",
    "DisabledModeInfo",
    "EXECUTION_TIME_CONSTRAINT",
    "FALLBACK_JUDGING_RELEASE",
    "ImplDataTypeInfo",
    "ImplSubElementInfo",
    "ImportModel",
    "LIST_READ_FROM_ITS_CONTAINER",
    "MAPPED_PORT_KINDS",
    "MultidimensionalTimeInfo",
    "OTHER_LIMIT",
    "PhysLimit",
    "PortApiOptionInfo",
    "PortComSpecInitInfo",
    "REPORT",
    "RawElement",
    "RecordElementInfo",
    "SRDataElementInfo",
    "SRInterfaceInfo",
    "ServerComSpecInfo",
    "SkipCategory",
    "SkipEffect",
    "SkipEntry",
    "SkipLog",
    "SkipReason",
    "StandardRule",
    "SwBaseTypeInfo",
    "SwcAccessInfo",
    "SwcAreaRefInfo",
    "SwcEventInfo",
    "SwcInfo",
    "SwcLocalAccessInfo",
    "SwcPortInfo",
    "SwcResultPointInfo",
    "SwcRunnableInfo",
    "SwcTimingInfo",
    "SwcVariableInfo",
    "TimingConstraintInfo",
    "UnitInfo",
    "VARIANT_RICH_DUPLICATE_CLAUSE",
    "UUID_CARRYING_TAGS",
    "VARIATION_POINT_READ_OWNERS",
    "ValueForm",
    "blank_short_name",
    "cite",
    "com_spec_block",
    "duplicate_name_reason",
    "exact_decimal",
    "is_infinite_limit",
    "local_tag",
    "not_supported",
    "parse_exact_number",
    "parse_float_literal",
    "parse_int_literal",
    "parse_xsd_boolean",
    "phys_limits",
    "read_arxml",
    "report_uncarried_uuid",
    "source_uuid",
    "stripped_spelling",
]
