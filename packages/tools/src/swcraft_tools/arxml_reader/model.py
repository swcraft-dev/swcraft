"""The records the reader produces: :class:`ImportModel`, every record it holds, and the skip log.

Also the tags those records name, the tag builder :func:`ar_tag` and :data:`AR_NS`, the reader's own name
for the AUTOSAR namespace.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal, NamedTuple

from swcraft_tools.arxml_reader.number_grammar import NUMBER_PADDING, OTHER_LIMIT, is_infinite_limit
from swcraft_tools.arxml_version import NAMESPACE as AR_NS
from swcraft_tools.arxml_version import (
    ArxmlVersion,
    release_of_schema_filename,
)


def ar_tag(tag: str) -> str:
    """Build a namespace-qualified AUTOSAR tag for ElementTree find/findall."""
    return f"{{{AR_NS}}}{tag}"


SHORT_NAME = ar_tag("SHORT-NAME")
ELEMENTS = ar_tag("ELEMENTS")

# Element kinds the reader recognizes directly inside an ELEMENTS block and indexes for a later pass to interpret
# (imported, reduced, or skipped and reported) -- not a "will be imported" set. Anything else found there (a
# vendor extension, an unmodeled AUTOSAR kind) goes to SkipLog, so an export dialect variant degrades to a report
# line, never a crash.
KNOWN_ELEMENT_TAGS = frozenset(
    {
        "SW-BASE-TYPE",
        "IMPLEMENTATION-DATA-TYPE",
        "APPLICATION-PRIMITIVE-DATA-TYPE",
        "APPLICATION-RECORD-DATA-TYPE",
        "APPLICATION-ARRAY-DATA-TYPE",
        "COMPU-METHOD",
        "UNIT",
        "DATA-CONSTR",
        "DATA-TYPE-MAPPING-SET",
        "SENDER-RECEIVER-INTERFACE",
        "CLIENT-SERVER-INTERFACE",
        "APPLICATION-SW-COMPONENT-TYPE",
        "COMPOSITION-SW-COMPONENT-TYPE",
        "SWC-IMPLEMENTATION",
        # A component's execution-time budgets. The other timing views (VFB-, ECU-, SYSTEM-, SW-COMPOSITION-,
        # BSW-MODULE-TIMING) stay unrecognized tags.
        "SWC-TIMING",
        "CONSTANT-SPECIFICATION",
        "SW-ADDR-METHOD",
        "SYSTEM",
    }
)


def local_tag(qualified_tag: str) -> str:
    """Strip the namespace: ``{http://autosar.org/schema/r4.0}TAG`` -> ``TAG``."""
    if qualified_tag.startswith("{"):
        return qualified_tag.split("}", 1)[1]
    return qualified_tag


def source_uuid(el: ET.Element) -> str | None:
    """The ``UUID`` attribute of *el* as written, byte for byte, or ``None`` when it is absent or empty.

    ``Identifiable.uuid`` is an ``AR:STRING--SIMPLE``, so any form is kept: a ``DCE:`` prefix, a bare UUID,
    whitespace. An empty value is no identity (the model refuses an empty ``uuid``); the reader reports it
    (``reporting.report_documentation_group``).
    """
    return el.get("UUID") or None


@dataclass
class RawElement:
    """One indexed ARXML element: AUTOSAR path, local tag, live ElementTree node and DESC text ("" when none)."""

    path: str
    tag: str
    node: ET.Element
    description: str = ""


class SkipCategory(StrEnum):
    """Whose problem a skipped element is -- the three sections of the import report.

    Set where the entry is recorded, never inferred afterwards from the reason's text.
    """

    #: The file breaks a rule of the standard, quoted as a :class:`StandardRule`.
    #: The fix belongs to whoever made the file.
    EXPORT_DEFECT = "export-defect"
    #: SWCraft's own gap or SWCraft's own stricter rule; also the default of a
    #: site no classification names. The fix is SWCraft's.
    NOT_SUPPORTED = "not-supported"
    #: The file references content it does not declare. The fix is to bring
    #: that content; until then the stubs stand in for it.
    OUTSIDE_FILE = "outside-file"


class StandardRule(StrEnum):
    """The closed set of normative rules an :attr:`SkipCategory.EXPORT_DEFECT` entry cites.

    Each value is the rule's id as the standard prints it, without brackets. Every member has **the same id and
    the same normative text** in R4.2.2 and R4.3.0, which lets :func:`cite` print either release's name before
    it -- with two exceptions: :attr:`TEXT_VALUE_UNDER_A_TABLE_ONLY`, whose list of categories differs and which is
    cited only where the two releases agree, and :attr:`ONE_RESULT_POINT_PER_CALL`, whose count differs (exactly
    one, at most one) and which is cited only where the release it names forbids what the file states. GST is
    ``AUTOSAR_TPS_GenericStructureTemplate.txt``, SWCT ``AUTOSAR_TPS_SoftwareComponentTemplate.txt``, each in its
    release's directory; a line is where the item starts.

    A rule is added only after its text was read in both releases: a reason that cannot be shown to break a quoted
    rule stays :attr:`SkipCategory.NOT_SUPPORTED`.

    **One value is not an id.** :attr:`C_IDENTIFIER_FORM` cites a primitive type's class table, ``GST primitive
    CIdentifier``: the ``CIdentifier`` pattern is the type's own definition, enforced by both schemas, and no
    ``constr_``, ``TPS_GST_`` or ``TPS_SWCT_`` item restates it. Its table number differs between the releases
    (4.31, 4.49), so the value names the table by its title, the same in both.

    **One sentence names a table by its release's number.** :attr:`COMPU_ATTRIBUTES_BY_CATEGORY` is
    ``[constr_1375]``, whose sentence is the same in both releases but for the table's number (5.74, 5.78). The
    member cites one row of that table, the same in both; its comment says which.
    """

    #: An instance reference's first context element is a feature of its base,
    #: and each later one a feature of the type of the element before it -- GST
    #: R4.2.2 :5299, R4.3.0 :6151.
    INSTANCE_REF_CONTEXT = "constr_2530"
    #: The context features in order, then the target, form the path from the
    #: root to the inner instance, the target always the last element of the
    #: instance reference -- GST R4.2.2 :5295,
    #: R4.3.0 :6147.
    INSTANCE_REF_PATH = "TPS_GST_00162"
    #: "The content of shortName needs to be unique (case insensitive) within a
    #: given Identifiable." -- GST R4.2.2 :2635, R4.3.0 :2711.
    SHORT_NAME_UNIQUE = "constr_2508"
    #: "A DelegationSwConnector can only connect PortPrototypes of the same kind,
    #: i.e. PPortPrototype to PPortPrototype and RPortPrototype to
    #: RPortPrototype." -- SWCT R4.2.2 :3504, R4.3.0 :3854.
    DELEGATION_SAME_KIND = "constr_1032"
    #: "Each pair of PortPrototypes can only be connected by one and only one
    #: SwConnector." -- SWCT R4.2.2 :3513, R4.3.0 :3863.
    ONE_CONNECTOR_PER_PAIR = "constr_1086"
    #: "A DelegationSwConnector can only connect a PortPrototype of a
    #: SwComponentPrototype that is owned by the same CompositionSwComponentType
    #: that also owns the connected delegation PortPrototype." -- SWCT R4.2.2
    #: :3530, R4.3.0 :3880.
    DELEGATION_INSIDE_COMPOSITION = "constr_1088"
    #: "Two SwComponentPrototypes are eventually connected by hooking up a
    #: PPortPrototype or PRPortPrototype of one SwComponentPrototype to a
    #: compatible RPortPrototype or PRPortPrototype of the other
    #: SwComponentPrototypes." -- SWCT R4.2.2 :2877, R4.3.0 :3228. Cited for an
    #: assembly of two provide or two require ports, whatever their interfaces.
    CONNECT_PROVIDE_TO_REQUIRE = "TPS_SWCT_01113"
    #: Two ports typed by port interfaces of different kinds cannot be
    #: connected; the subclasses of ``DataInterface`` are the exception and
    #: connect to each other -- SWCT R4.2.2 :3949,
    #: R4.3.0 :4300.
    CONNECT_SAME_INTERFACE_KIND = "constr_1036"
    #: A data prototype typed by an application primitive data type takes its initial value as an application
    #: value specification; when that type is an enumeration, the value names one of the text values (``vt``,
    #: ``shortLabel`` or ``symbol``) its compu scales define -- SWCT R4.2.2 :21113, R4.3.0 :23511. The first
    #: sentence of ``constr_1221`` is cited for a prototype's own value of an application primitive type that is
    #: not an application value (numerical form or a text value); the second for an initial value that matches none
    #: of its enumeration's literals.
    APPLICATION_VALUE_FOR_AN_APPLICATION_PRIMITIVE = "constr_1221"
    #: "If a DataPrototype is typed by an ImplementationDataType its initValue shall not be provided by an
    #: ApplicationValueSpecification." -- SWCT R4.2.2 :21119, R4.3.0 :23522. Cited for a prototype's own value
    #: under an implementation type with no table given in the application form.
    NO_APPLICATION_VALUE_FOR_AN_IMPLEMENTATION_TYPE = "constr_1385"
    #: A data prototype typed by an implementation data type whose compu method is of category ``TEXTTABLE`` or
    #: ``BITFIELD_TEXTTABLE`` takes a text value specification, and the value names one of the text values
    #: (``vt``, ``shortLabel`` or ``symbol``) its compu scales define -- SWCT R4.2.2 :15421, R4.3.0 :16544 (the
    #: same two categories in both). Cited for a prototype's own value under such a type that is not a text value
    #: naming one of its scales.
    TABLE_INIT_IS_A_TEXT_VALUE = "constr_1225"
    #: A text value specification belongs only under a data type whose compu method, in the role
    #: ``ImplementationDataType.swDataDefProps.compuMethod``, is of category ``TEXTTABLE`` or
    #: ``BITFIELD_TEXTTABLE`` -- SWCT R4.3.0 :21951, R4.2.2 :20008. **The one member whose two releases' lists
    #: differ:** R4.2.2 names SCALE_LINEAR_AND_TEXTTABLE and SCALE_RATIONAL_AND_TEXTTABLE beside the two, R4.3.0
    #: does not. Cited only where both forbid the text value: a text value under a type whose compu method, in that
    #: role, is of neither the two categories nor the two mixed ones -- under an application primitive type, whose
    #: compu method is in no implementation type's role, and under an implementation type that references none.
    TEXT_VALUE_UNDER_A_TABLE_ONLY = "constr_1284"
    #: A reference (an association of the meta-model) is written as a
    #: case-sensitive path of short names, absolute or relative, together with
    #: the destination type of the reference -- GST R4.2.2 :5753, R4.3.0
    #: :6728. The destination types, from the class tables:
    #: ``AutosarDataPrototype.type`` is an ``AutosarDataType`` (SWCT R4.2.2
    #: :13888, R4.3.0 :14836), ``ApplicationCompositeElementDataPrototype.type``
    #: an ``ApplicationDataType`` (:13908 in Table 5.30, :14857 in Table 5.31) and
    #: ``SwDataDefProps.implementationDataType`` an ``ImplementationDataType``
    #: (:14768, :15882); a ``SwBaseType`` is none of the three (:13479,
    #: :14239). ``ApplicationArrayElement`` and ``ApplicationRecordElement``
    #: take that ``type`` from their base ``ApplicationCompositeElementDataPrototype``
    #: (Base rows R4.2.2 :11881 in Table 5.13 and :12342 in Table 5.17, R4.3.0
    #: :12476 and :13095, the same table numbers); an ``ImplementationDataType``'s
    #: bases name ``AutosarDataType`` and no ``ApplicationDataType`` (Table 5.19,
    #: R4.2.2 :12534-12536, R4.3.0 :13287-13289). The schemas say the same: the
    #: ``TYPE-TREF`` of ``APPLICATION-COMPOSITE-ELEMENT-DATA-PROTOTYPE``, the group
    #: both element types include (``AUTOSAR_4-2-2.xsd:1611`` and ``:2127``,
    #: ``AUTOSAR_4-3-0.xsd:2067`` and ``:2777``), takes a ``DEST`` of
    #: ``APPLICATION-DATA-TYPE--SUBTYPES-ENUM`` (``AUTOSAR_4-2-2.xsd:1678``,
    #: ``AUTOSAR_4-3-0.xsd:2134``), whose five values are the application kinds
    #: alone (``AUTOSAR_4-2-2.xsd:1767-1775``, ``AUTOSAR_4-3-0.xsd:2318-2326``).
    #: Cited for a reference of one of the three that names a ``SW-BASE-TYPE``,
    #: and for a record or array element whose type reference names an
    #: ``IMPLEMENTATION-DATA-TYPE``.
    REFERENCE_DESTINATION_TYPE = "TPS_GST_00020"
    #: "If true, enforce minimum multiplicity; otherwise, it is "0"." -- GST
    #: R4.2.2 :1331, R4.3.0 :1408; ``Referrable.shortName`` has multiplicity 1
    #: and ``Tags: xml.enforceMinMultiplicity=true`` (R4.2.2 :2538 and :2542,
    #: R4.3.0 :2614 and :2618). Cited for a missing or blank ``SHORT-NAME``.
    SHORT_NAME_REQUIRED = "TPS_GST_00057"
    #: "The table 5.49 defines the supported combinations of swImplPolicy and swCalibrationAccess attribute
    #: setting." -- SWCT R4.2.2 :15613 (Table 5.49), R4.3.0 :16760 (the same sentence naming Table 5.50, whose rows
    #: are identical): ``queued`` supports ``notAccessible`` only, ``measurementPoint`` ``readOnly`` only, ``fixed``
    #: ``notAccessible`` only, ``const`` not ``readWrite``. Cited for a data element's ``SW-CALIBRATION-ACCESS`` its
    #: ``SW-IMPL-POLICY`` does not support.
    CALIBRATION_ACCESS_SUPPORTED = "constr_1017"
    #: "If the value of this attribute is set to queued then QueuedSenderComSpec
    #: and/or QueuedReceiverComSpec shall be defined." -- SWCT R4.2.2 :7734,
    #: R4.3.0 :8221 (the attribute is ``dataElement.swDataDefProps.swImplPolicy``).
    #: Cited for a component's require port that defines no
    #: ``QUEUED-RECEIVER-COM-SPEC`` for a queued data element of its interface.
    QUEUED_COM_SPEC_DEFINED = "TPS_SWCT_01219"
    #: "CompositionSwComponentTypes shall not own PortPrototypes typed by
    #: PortInterfaces where the attribute isService is set to true." -- SWCT
    #: R4.2.2 :4016, R4.3.0 :4369. Cited for a composition's port on such an
    #: interface.
    NO_SERVICE_PORT_ON_A_COMPOSITION = "constr_1174"
    #: "The SwDataDefProps.swImplPolicy of a VariableDataPrototype referenced by
    #: a VariableAccess aggregated in the role dataReceivePointByValue shall not
    #: be set to queued." -- SWCT R4.2.2 :25448, R4.3.0 :28306. Cited for a
    #: ``DATA-RECEIVE-POINT-BY-VALUE`` on a queued data element.
    NO_QUEUED_RECEIVE_BY_VALUE = "constr_1277"
    #: "The swImplPolicy of the VariableDataPrototype referenced by a VariableAccess in role dataReadAccess shall
    #: not be set to queued." -- SWCT R4.2.2 :25331, R4.3.0 :28449. Cited for a ``DATA-READ-ACCESSS`` entry (an implicit
    #: read) of a queued data element.
    NO_QUEUED_IMPLICIT_READ = "constr_2020"
    #: A non-queued receiver com-spec with ``enableUpdate`` true must not reference a data element that a variable
    #: access in the role ``dataReadAccess`` references -- SWCT R4.2.2 :7950, R4.3.0 :8450. Cited for an implicit
    #: read of a data element whose port's com-spec states ``ENABLE-UPDATE`` true.
    NO_ENABLE_UPDATE_FOR_AN_IMPLICIT_READ = "constr_1103"
    #: "A ClientServerOperation of a particular RPortPrototype shall be mutually exclusive referenced by either a
    #: SynchronousServerCallPoints or an AsynchronousServerCallPoints." -- SWCT R4.2.2 :25868, R4.3.0 :28782.
    #: Cited for an operation of one port a component calls both synchronously and asynchronously
    #: (``rule:swc.call.mixed-synchrony``).
    CALL_SYNCHRONY_EXCLUSIVE = "constr_2022"
    #: "The timeout values of all ServerCallPoints referencing the same instance of ClientServerOperation in a
    #: RPortPrototype shall be identical." -- SWCT R4.2.2 :25875, R4.3.0 :28789. Cited for the asynchronous calls
    #: of one operation of one port stating different timeouts, an absent ``TIMEOUT`` beside a stated one
    #: included (``rule:swc.call.timeout-mismatch``).
    CALL_TIMEOUTS_IDENTICAL = "constr_2023"
    #: "A RunnableEntity referenced by an InitEvent in the role startOnEvent may aggregate an
    #: AsynchronousServerCallPoint but it shall not aggregate an AsynchronousServerCallResultPoint." -- SWCT
    #: R4.2.2 :24057, R4.3.0 :26717. Cited for a result point -- a poll's or a returns event's -- owned by a
    #: runnable an init event starts (``rule:swc.call.init-runnable-result``).
    NO_RESULT_POINT_IN_AN_INIT_RUNNABLE = "constr_1259"
    #: "The AsynchronousServerCallPoint has to be referenced by exactly one AsynchronousServerCallResultPoint."
    #: -- SWCT R4.2.2 :26048; "The AsynchronousServerCallPoint may be be referenced by at most one
    #: AsynchronousServerCallResultPoint." -- R4.3.0 :28964. **The second member whose text differs between the
    #: releases**, cited only where the release it names forbids what the file states: two or more result points
    #: of one call point under either release (``rule:swc.call.several-results``), and a call point with none only
    #: under a file that declares R4.2.2 (``rule:swc.call.async-without-result``), which :func:`cite` then prints
    #: as R4.2.2.
    ONE_RESULT_POINT_PER_CALL = "constr_2006"
    #: Within one ``EcuInstance``, the combination of a deployed runnable entity's ``RunnableEntity.symbol`` with
    #: its component's ``AtomicSwComponentType.symbol`` is unique: no two deployed runnable entities share one
    #: such combination -- System Template (``AUTOSAR_TPS_SystemTemplate.txt``) R4.2.2 :26114, R4.3.0 :30512;
    #: the SWCT's ``RunnableEntity.symbol`` row points to it (R4.2.2 :23620, R4.3.0 :26186). The System
    #: Template's ``AtomicSwComponentType.symbol`` is the SWCT's ``SymbolProps.symbol`` aggregated as
    #: ``symbolProps``. Two runnables of **one** component share that component's symbol, so two equal runnable
    #: symbols there are two equal combinations in every EcuInstance that deploys the component -- the inference
    #: this citation rests on. Cited for two or more runnables of one component whose stated ``SYMBOL`` texts are
    #: equal.
    SYMBOL_UNIQUE = "constr_2025"
    #: "A RunnableEntity that defines a VariableAccess in role writtenLocalVariable and readLocalVariable shall
    #: make use of AutosarVariableRef.localVariable." -- SWCT R4.2.2 :24930, R4.3.0 :27691. Cited for a local
    #: variable access whose ``ACCESSED-VARIABLE`` states an ``AUTOSAR-VARIABLE-IREF`` or an
    #: ``AUTOSAR-VARIABLE-IN-IMPL-DATATYPE``.
    LOCAL_VARIABLE_REFERENCE = "TPS_SWCT_01521"
    #: The variable a ``localVariable`` reference names belongs to the same internal behaviour as the runnable,
    #: and it is declared in the role ``implicitInterRunnableVariable`` or ``explicitInterRunnableVariable`` --
    #: SWCT R4.2.2 :24934, R4.3.0 :27695. Cited for a ``LOCAL-VARIABLE-REF`` that names no variable of its own
    #: behaviour.
    LOCAL_VARIABLE_OWNER = "constr_2026"
    #: "This datatype represents a string, that follows the rules of
    #: C-identifiers." with ``xml.xsd.pattern=[a-zA-Z_][a-zA-Z0-9_]*`` -- GST
    #: R4.2.2 Table 4.31 *Primitive CIdentifier* (:3203), R4.3.0 Table 4.49
    #: (:3910); both schemas enforce it (``C-IDENTIFIER--SIMPLE``, XSD 4.2.2
    #: :8295, 4.3.0 :9281). **Not a rule id**: the class docstring says why.
    #: Cited for a ``SYMBOL`` whose text, as written, is not a C identifier.
    C_IDENTIFIER_FORM = "GST primitive CIdentifier"
    #: Which attributes a compu method and its related meta-classes may hold depends on its category, as a table
    #: of the template restricts them (Table 5.74 in R4.2.2) -- SWCT R4.2.2 :17401 (Table 5.74, caption :17445);
    #: R4.3.0 :18891 names Table 5.78 (caption :18928) in the same sentence. Cited for the table's
    #: ``CompuScale.shortLabel`` row, the same in both releases -- ``N/A`` in the ``LINEAR`` column (R4.2.2
    #: :17438, R4.3.0 :18921). The ``compuPhysToInternal`` row is **not** the same in the two (``LINEAR``: ``D``
    #: at R4.2.2 :17431, ``D(1)`` at R4.3.0 :18914) and is not what this member cites. Cited for a
    #: ``SHORT-LABEL`` on the scale of a ``LINEAR`` compu method; descriptive, a label changes no behaviour.
    COMPU_ATTRIBUTES_BY_CATEGORY = "constr_1375"


#: The release a file that declares no release SWCraft writes is judged
#: against: the later of the two. SWCraft does not claim to know a later
#: release's ids (R22-11, for one, retired ``[constr_2530]`` in favour of
#: ``[TPS_GST_00386]`` and ``[constr_2626]``), and the report's heading says
#: which release it cited from.
FALLBACK_JUDGING_RELEASE = ArxmlVersion.V4_3_0


def cite(rule: StandardRule, release: ArxmlVersion | None) -> str:
    """The printed citation of *rule* in *release*: ``R4.2.2 [constr_2530]``.

    *release* is the file's :attr:`ImportModel.declared_release`; ``None`` cites
    :data:`FALLBACK_JUDGING_RELEASE`. The value that is not an id prints the same way,
    ``R4.3.0 [GST primitive CIdentifier]`` (:attr:`StandardRule.C_IDENTIFIER_FORM`).
    """
    judged_by = FALLBACK_JUDGING_RELEASE if release is None else release
    return f"R{judged_by} [{rule}]"


def _check_rule(category: SkipCategory, rule: StandardRule | None) -> None:
    """A defect cannot exist without its rule, and nothing else carries one.

    The type checks are load-bearing: both enums are ``StrEnum``s, so a bare ``"export-defect"`` compares equal
    to the member and would slip past the identity tests below.
    """
    if not isinstance(category, SkipCategory):
        raise TypeError(f"category must be a SkipCategory, got {category!r}")
    if rule is not None and not isinstance(rule, StandardRule):
        raise TypeError(f"rule must be a StandardRule or None, got {rule!r}")
    if category is SkipCategory.EXPORT_DEFECT and rule is None:
        raise ValueError("an export defect must cite the StandardRule the file breaks")
    if category is not SkipCategory.EXPORT_DEFECT and rule is not None:
        raise ValueError(f"only an export defect cites a rule; {category} was given {rule}")


@dataclass(frozen=True)
class SkipReason:
    """A reason-returning helper's answer: the text and its category, decided together.

    Helpers that return why an element cannot be mapped return this instead of a bare string, so the category is
    decided where the cause is known and passed on whole (:meth:`SkipLog.record_reason`). The constructor applies
    :class:`SkipEntry`'s rule, so a defect reason cannot exist without its rule either.
    """

    text: str
    category: SkipCategory
    rule: StandardRule | None = None

    def __post_init__(self) -> None:
        _check_rule(self.category, self.rule)


#: The sentence a duplicate-name reason gains in a variant-rich file. Both
#: releases let a (not-yet-bound) variant-rich model repeat a shortName:
#: ``[TPS_GST_00251]`` (GST R4.2.2 :7772, R4.3.0 :8816) substitutes
#: ``[constr_2508]`` by ``[constr_2512]`` for such models, and SWCraft binds no
#: variant, so it cannot tell variant alternatives from a real duplicate. The
#: line is SWCraft's (section 2) and carries no citation in its sentence.
VARIANT_RICH_DUPLICATE_CLAUSE = (
    "-- the file carries variation points, whose alternatives may share a name; SWCraft binds no variant"
)


def duplicate_name_reason(text: str, *, variant_rich: bool) -> SkipReason:
    """The category of a duplicate name among one parent's children, decided per file.

    In a file that carries no ``VARIATION-POINT`` the two declarations share one AUTOSAR name space, so the file
    breaks ``[constr_2508]`` (:attr:`StandardRule.SHORT_NAME_UNIQUE`) and *text* is returned unchanged. In a
    variant-rich file (:attr:`ImportModel.variant_rich`) the line is :attr:`SkipCategory.NOT_SUPPORTED` and
    *text* gains :data:`VARIANT_RICH_DUPLICATE_CLAUSE`.

    **What this does not reach:** the flag is per file, not per element, so a variant-rich file's *genuine*
    duplicate -- not variant alternatives, or alternatives whose ``shortLabel``s also collide, which
    ``[constr_2512]`` itself forbids -- is section 2 as well, the conservative side.
    """
    if variant_rich:
        return SkipReason(f"{text} {VARIANT_RICH_DUPLICATE_CLAUSE}", SkipCategory.NOT_SUPPORTED)
    return SkipReason(text, SkipCategory.EXPORT_DEFECT, StandardRule.SHORT_NAME_UNIQUE)


def not_supported(text: str) -> SkipReason:
    """*text* as SWCraft's own refusal: :attr:`SkipCategory.NOT_SUPPORTED`, no rule."""
    return SkipReason(text, SkipCategory.NOT_SUPPORTED)


def blank_short_name(text: str = "missing or blank SHORT-NAME") -> SkipReason:
    """*text* as the file's defect of a missing or blank ``SHORT-NAME``.

    :attr:`SkipCategory.EXPORT_DEFECT` citing ``[TPS_GST_00057]``
    (:attr:`StandardRule.SHORT_NAME_REQUIRED`), decided here once for every
    element and member kind the importer skips for it; *text* names which one.
    """
    return SkipReason(text, SkipCategory.EXPORT_DEFECT, StandardRule.SHORT_NAME_REQUIRED)


#: What an entry does to ``import component``: :data:`ABORT` -- the value changes what an RTE or an integrator
#: does, so the lossy-import refusal applies -- or :data:`REPORT` -- the value documents or annotates, so the entry
#: is printed in the pre-write preview and under ``--dry-run`` in the *Not carried from the file* block and the
#: import goes past it. ``import model`` prints both alike, in their sections.
SkipEffect = Literal["abort", "report"]
ABORT: SkipEffect = "abort"
REPORT: SkipEffect = "report"
_SKIP_EFFECTS = frozenset({ABORT, REPORT})


@dataclass
class SkipEntry:
    """One reason an element did not make it into the ImportModel.

    ``category`` and ``effect`` are required with no default, so a site cannot forget to choose them; ``rule`` is
    required for :attr:`SkipCategory.EXPORT_DEFECT` and forbidden otherwise, checked here. ``effect`` is
    :data:`ABORT` or :data:`REPORT`, what the entry does to ``import component``; a chained entry inherits its
    cause's (:meth:`SkipLog.record_chained`). ``reason`` stays mutable: a chained entry is re-worded once its
    target is written as a stub.
    """

    path: str
    tag: str
    reason: str
    category: SkipCategory = field(kw_only=True)
    rule: StandardRule | None = field(default=None, kw_only=True)
    effect: SkipEffect = field(kw_only=True)

    def __post_init__(self) -> None:
        _check_rule(self.category, self.rule)
        if self.effect not in _SKIP_EFFECTS:
            raise ValueError(f"effect must be one of {sorted(_SKIP_EFFECTS)}, got {self.effect!r}")


@dataclass
class SkipLog:
    """Append-only collector of skipped elements: element path + tag + reason.

    Every importer step that chooses not to import something records the reason here instead of raising:
    skip-and-report is the importer's failure mode, not an exceptional path.

    It also indexes the **first** :data:`ABORT` entry recorded at each path (:meth:`first_at`): the one that
    decided the element's fate, and the root a chained entry inherits its category, rule and effect from
    (:meth:`record_chained`). A :data:`REPORT` entry documents an element that is imported, so it decides no fate.
    """

    entries: list[SkipEntry] = field(default_factory=list)
    _first: dict[str, SkipEntry] = field(default_factory=dict, init=False, repr=False, compare=False)
    #: The first entry recorded at each ``(path, tag)``, of either effect (:meth:`first_tagged`).
    _first_tagged: dict[tuple[str, str], SkipEntry] = field(default_factory=dict, init=False, repr=False, compare=False)
    #: The ``(path, tag, reason)`` of every text-form line recorded (:func:`report_text_form`): an indexed
    #: element's ``DESC`` is judged by the index and by its kind's reader, so the second judgement is a set lookup.
    text_forms_reported: set[tuple[str, str, str]] = field(default_factory=set, init=False, repr=False, compare=False)

    def record(
        self,
        path: str,
        tag: str,
        reason: str,
        *,
        category: SkipCategory,
        rule: StandardRule | None = None,
        effect: SkipEffect,
    ) -> SkipEntry:
        entry = SkipEntry(path=path, tag=tag, reason=reason, category=category, rule=rule, effect=effect)
        self.entries.append(entry)
        self._first_tagged.setdefault((path, tag), entry)
        if effect == ABORT:
            # A descriptive entry is never a root a chained entry inherits from.
            self._first.setdefault(path, entry)
        return entry

    def record_reason(
        self, path: str, tag: str, reason: SkipReason, *, prefix: str = "", effect: SkipEffect
    ) -> SkipEntry:
        """Record *reason* whole: its text (after *prefix*, such as ``"inner end: "``), category and rule.

        The one place a reason-returning helper's answer becomes an entry, so a wrapping site cannot drop the
        category. *effect* has no default, as on :meth:`record`.
        """
        return self.record(
            path, tag, f"{prefix}{reason.text}", category=reason.category, rule=reason.rule, effect=effect
        )

    def record_chained(self, path: str, tag: str, reason: str, *, root: SkipEntry) -> SkipEntry:
        """Record an entry skipped only because *root* was: it inherits *root*'s category, rule and effect.

        The entry's own *reason* names the root, so a chained line in the defects section says which element the
        cited rule is about.
        """
        return self.record(path, tag, reason, category=root.category, rule=root.rule, effect=root.effect)

    def first_at(self, path: str) -> SkipEntry | None:
        """The first entry recorded at *path*, or ``None`` when nothing was."""
        return self._first.get(path)

    def first_tagged(self, path: str, tag: str) -> SkipEntry | None:
        """The first entry recorded at ``(path, tag)``, whatever its effect, or ``None`` when nothing was."""
        return self._first_tagged.get((path, tag))

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self):
        return iter(self.entries)

    def __bool__(self) -> bool:
        return bool(self.entries)


# ---------------------------------------------------------------------------
# Typed data-type element content
#
# These dataclasses mirror the ARXML shape (paths, categories, raw refs), not SWCraft schema models: the
# translation is arxml_import's job, so this module never imports schema.py.
# ---------------------------------------------------------------------------


@dataclass
class SwBaseTypeInfo:
    """One SW-BASE-TYPE: the AUTOSAR leaf bit-representation type. Maps to a SWCraft `base_type`.

    The last three fields map to nothing and are read for the merge alone: `[constr_1220]` makes two SW-BASE-TYPEs
    of one name the same definition only when BASE-TYPE-SIZE, BASE-TYPE-ENCODING, NATIVE-DECLARATION, BYTE-ORDER
    and MEM-ALIGNMENT -- and the CATEGORY -- all agree, and the merge may never silently assume a property it
    cannot see is equal.

    `encoding` and `native_declaration` are the element's text exactly as written, surrounding whitespace
    included: the writer writes each as the model holds it. Only the merge strips them.

    The last three are kept as the export spelled them: `None` when the element does not declare the property,
    unparsed and stripped of surrounding whitespace otherwise (`declared_text`). MEM-ALIGNMENT is a
    PositiveInteger, so `8` and `08` are one alignment and two texts; comparing the texts refuses a merge the
    standard would allow, the fail-closed direction, where parsing would map an unreadable value onto the `None`
    an absent one gets. A refused merge is a conflicting group, which imports **neither** member and dangles
    every reference into the group.
    """

    path: str
    name: str
    size: int | None
    encoding: str
    native_declaration: str
    description: str
    byte_order: str | None = None
    mem_alignment: str | None = None
    category: str | None = None
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass(frozen=True)
class ImplSubElementInfo:
    """One ``IMPLEMENTATION-DATA-TYPE-ELEMENT`` of a ``STRUCTURE`` or an ``ARRAY``.

    Every value is read at the sub-element's **own** node -- its own ``SW-DATA-DEF-PROPS`` conditional's direct
    children -- so a nested inline member's references are never read as its parent's. ``ARRAY-SIZE``,
    ``ARRAY-SIZE-SEMANTICS`` and ``ARRAY-SIZE-HANDLING`` sit on the sub-element in AUTOSAR, so they are read here
    and are ``None`` where it declares none; ``array_size`` is ``None`` for an unreadable size as well.

    What this does **not** carry: a nested inline member's own children. ``nested_sub_elements`` counts them so
    the importer can name the shape it does not model.
    """

    name: str
    category: str
    impl_type_ref: str | None
    base_type_ref: str | None
    array_size: int | None = None
    array_size_semantics: str | None = None
    array_size_handling: str | None = None
    nested_sub_elements: int = 0
    #: The element's own ``DESC``. A record's element carries it into ``ImplementationElement.description``; an
    #: array's one element is no model element, so the reader reports it instead (:func:`read_impl_data_type`).
    description: str = ""
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class ImplDataTypeInfo:
    """One IMPLEMENTATION-DATA-TYPE; its CATEGORY decides what it maps to.

    VALUE (BASE-TYPE-REF -> SW-BASE-TYPE) maps to `value_type`; TYPE_REFERENCE (IMPLEMENTATION-DATA-TYPE-REF ->
    another impl type) maps to `reference_type`, one step: its `base` is the type the reference names.

    The three composite categories' content is read without deciding what is imported: a ``STRUCTURE``'s or an
    ``ARRAY``'s ``SUB-ELEMENTS`` in order, and a ``DATA_REFERENCE``'s ``SW-POINTER-TARGET-PROPS`` -- its
    ``TARGET-CATEGORY``, the target's ``IMPLEMENTATION-DATA-TYPE-REF`` (or ``BASE-TYPE-REF``, a ``void``
    target's shape), whether the target props nest another pointer inline, and the tag of every other qualifier,
    so none is dropped in silence. Each defaults to "absent".
    """

    path: str
    name: str
    category: str
    base_type_ref: str | None
    impl_type_ref: str | None
    description: str
    sub_elements: tuple[ImplSubElementInfo, ...] = ()
    pointer_target_category: str | None = None
    pointer_target_ref: str | None = None
    pointer_target_base_type_ref: str | None = None
    pointer_target_nested: bool = False
    pointer_target_qualifiers: tuple[str, ...] = ()
    #: The ``DATA-CONSTR-REF`` of the type's first conditional, and the closed bounds
    #: :func:`_carry_value_type_ranges` reads for a ``VALUE`` type from the first rule's ``INTERNAL-CONSTRS`` --
    #: ``None`` where no bound is carried. A bound is the model value that holds the source's text exactly
    #: (:func:`parse_exact_number`): a ``float`` where one does, the ``int`` for an integer no float holds (a
    #: 64-bit limit above 2**53), and nothing for a float spelling no float holds exactly.
    data_constr_ref: str | None = None
    value_min: int | float | None = None
    value_max: int | float | None = None
    #: The ``COMPU-METHOD-REF`` of the type's first conditional, ``None`` when it states none.
    compu_method_ref: str | None = None
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class AppPrimitiveDataTypeInfo:
    """One APPLICATION-PRIMITIVE-DATA-TYPE.

    Maps to ``enum`` when its ``COMPU-METHOD-REF`` resolves to a TEXTTABLE compu-method and to
    ``application_type`` otherwise. The three references below are the whole of the ``SwDataDefProps`` content the
    model holds -- a unit, a conversion and a range; everything else the conditional carries is reported by
    :func:`read_app_primitive_data_type`.
    """

    path: str
    name: str
    compu_method_ref: str | None
    description: str
    unit_ref: str | None = None
    data_constr_ref: str | None = None
    #: The declared ``CATEGORY``, stripped, or ``""`` where the export declares none. No model field carries it
    #: (SWCraft writes both kinds as ``VALUE``), but the merge's equality row needs it: two declarations of one
    #: ``SHORT-NAME`` differing only in ``CATEGORY`` are two different declarations. The importer, not the
    #: reader, reports its loss on re-export.
    category: str = ""
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class RecordElementInfo:
    """One APPLICATION-RECORD-ELEMENT: a named, typed field of an APPLICATION-RECORD-DATA-TYPE."""

    name: str
    type_ref: str
    #: Carried into ``RecordField.description``.
    description: str = ""
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class AppRecordDataTypeInfo:
    """One APPLICATION-RECORD-DATA-TYPE. Maps to `record`, fields from its APPLICATION-RECORD-ELEMENT children."""

    path: str
    name: str
    elements: list[RecordElementInfo]
    description: str
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class AppArrayDataTypeInfo:
    """One APPLICATION-ARRAY-DATA-TYPE as `array`: element type and MAX-NUMBER-OF-ELEMENTS from its ELEMENT."""

    path: str
    name: str
    element_type_ref: str
    max_number_of_elements: int | None
    description: str
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class CompuScaleInfo:
    """One COMPU-SCALE inside a TEXTTABLE COMPU-METHOD: an integer value paired with its literal text (VT)."""

    value: int
    literal: str
    #: The ``COMPU-SCALE``'s own ``DESC``, carried into ``EnumLiteral.description``.
    description: str = ""
    #: The scale's ``UPPER-LIMIT`` text minus surrounding whitespace (``None`` when absent), and both limits'
    #: ``INTERVAL-TYPE``s. The writer writes a literal as a single-point interval, ``UPPER-LIMIT`` equal to
    #: ``LOWER-LIMIT`` and both ``CLOSED``, so the mapper reports a scale whose upper limit or interval says
    #: anything else.
    upper_limit: str | None = None
    lower_interval: str | None = None
    upper_interval: str | None = None
    #: Whether the scale states a ``SYMBOL`` (a flag; SWCraft holds no symbol). R4.3's ``[TPS_SWCT_01696]``
    #: ranks a scale's ``symbol`` above its ``vt``, so a text value under a table one of whose scales states one
    #: cannot be shown to name the entry SWCraft holds.
    states_symbol: bool = False
    #: The scale's ``SHORT-LABEL`` as written, ``None`` when absent. ``[constr_1221]`` and ``[constr_1225]``
    #: admit a text value matching a scale's ``shortLabel``; SWCraft holds one name per entry, its ``VT``, so a
    #: text equal to a label alone is not carried and the import judge names that cause.
    short_label: str | None = None


@dataclass
class CompuRationalScaleInfo:
    """One COMPU-SCALE's ``COMPU-RATIONAL-COEFFS``, as the export spelled it.

    The coefficients are kept as their **source literals**, not floats, because "the denominator is 1" is judged
    through ``fractions.Fraction`` on the literal: ``0.1`` is not exactly a float. Both tuples are empty for a
    scale that carries no ``COMPU-RATIONAL-COEFFS``.
    """

    numerator: tuple[str, ...]
    denominator: tuple[str, ...]
    #: The scale's ``LOWER-LIMIT`` / ``UPPER-LIMIT`` texts minus surrounding whitespace and their
    #: ``INTERVAL-TYPE``s, ``None`` when absent. ``[TPS_SWCT_01548]`` reads a ``LINEAR`` scale's limits as the
    #: conversion's scope, the values before it is applied, which the type's ``DATA-CONSTR`` does not state, so
    #: the mapper reads them into the method's ``limits``.
    lower_limit: str | None = None
    lower_interval: str | None = None
    upper_limit: str | None = None
    upper_interval: str | None = None


@dataclass
class CompuMethodInfo:
    """One COMPU-METHOD.

    ``scales`` is only populated for CATEGORY=TEXTTABLE (reduced to an ``enum``). ``rational_scales`` is
    populated for every other category, one entry per ``COMPU-SCALE``, so a LINEAR method's single scale can be
    read as a ``conversion``. ``scale_count`` counts the ``COMPU-SCALE`` children whatever the category, because a
    scale whose coefficients are missing is still a scale.
    """

    path: str
    name: str
    category: str
    scales: list[CompuScaleInfo]
    description: str
    rational_scales: list[CompuRationalScaleInfo] = field(default_factory=list)
    scale_count: int = 0
    #: The method's own ``UNIT-REF`` -- what a ``linear`` element names as its ``unit`` -- ``None`` when it
    #: states none; and whether it states the ``COMPU-PHYS-TO-INTERNAL`` direction, which no element holds, so a
    #: method stating it is not created.
    unit_ref: str | None = None
    phys_to_internal: bool = False
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class UnitInfo:
    """One UNIT, imported as a ``unit`` element or read inline onto the type whose ``UNIT-REF`` names it.

    ``display_name`` is the ``DISPLAY-NAME``'s text **as written**, surrounding whitespace included, because the
    writer writes a ``unit`` exactly; ``None`` means no ``DISPLAY-NAME``, so the ``SHORT-NAME`` becomes the type's
    ``unit``. ``arxml_import.merge_verdict.carried_unit_text`` alone decides a blank one; both consumers ask it.
    """

    path: str
    name: str
    display_name: str | None
    description: str
    #: Each of ``FACTOR-SI-TO-UNIT``, ``OFFSET-SI-TO-UNIT`` and ``PHYSICAL-DIMENSION-REF`` the unit states, in the
    #: schema's order, as its tag and its text minus surrounding whitespace -- a relation to the SI system no
    #: ``unit`` element holds, so a unit stating one is not created. The merge compares the texts, so two
    #: declarations of one unit stating different values conflict.
    si_relation: tuple[tuple[str, str], ...] = ()
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class DataConstrInfo:
    """One DATA-CONSTR: an application type's ``range``, or a value type's bounds.

    Both limit pairs of the **first** ``DATA-CONSTR-RULE`` are read, and they are two quantities. The
    **physical** limits (``PHYS-CONSTRS``) are the interval an application type is declared within, carried as
    its ``range``. The **internal** limits (``INTERNAL-CONSTRS``) are in an implementation type's own units:
    never an application type's range, and carried as a ``VALUE`` implementation type's ``value_min`` /
    ``value_max`` where it names the constraint (:func:`_carry_value_type_ranges`). ``rule_count`` lets the
    mapper say so when the export declares more than one rule.
    """

    path: str
    name: str
    #: The model value that holds the limit's text exactly (:func:`parse_exact_number`).
    phys_lower: int | float | None
    phys_upper: int | float | None
    rule_count: int
    description: str
    #: Which of ``LOWER-LIMIT`` / ``UPPER-LIMIT`` the first rule declares and this reader could not parse as a
    #: number. ``phys_lower``/``phys_upper`` collapse absent and unreadable onto one ``None``, and an unreadable
    #: lower limit on a closed range would make the re-export silently assert less than the source did.
    unreadable_limits: frozenset[str] = frozenset()
    #: Which of the two the first rule declares as a finite number **no model value holds exactly** -- a float
    #: spelling such as ``16777217.000000001``, which the nearest binary float reads as ``16777217.0``. Such a
    #: bound is not carried: the writer would state a number the source never did.
    inexact_limits: frozenset[str] = frozenset()
    #: The first rule's ``PHYS-CONSTRS`` limit texts as spelled minus surrounding whitespace, ``None`` when
    #: absent, and their ``INTERVAL-TYPE``s: what the merge's limit signature compares and an own-side infinity
    #: (``INFINITE`` or the spelling) is read from.
    phys_lower_text: str | None = None
    phys_upper_text: str | None = None
    phys_lower_interval: str | None = None
    phys_upper_interval: str | None = None
    #: Whether the first rule's ``PHYS-CONSTRS`` holds any element, and its ``INTERNAL-CONSTRS`` -- present or
    #: not, the two limit texts as spelled minus surrounding whitespace with their ``INTERVAL-TYPE``s, and the
    #: tags of every other element it holds (:func:`_carry_value_type_ranges`).
    phys_present: bool = False
    internal_present: bool = False
    internal_lower_text: str | None = None
    internal_upper_text: str | None = None
    internal_lower_interval: str | None = None
    internal_upper_interval: str | None = None
    internal_other_tags: tuple[str, ...] = ()
    #: Every rule's ``INTERNAL-CONSTRS`` with the rule it sits in, reported as unread content unless a ``VALUE``
    #: implementation type reads the constraint (:func:`_carry_value_type_ranges`).
    internal_constrs: tuple[tuple[ET.Element, ET.Element], ...] = field(default=(), compare=False, repr=False)
    #: The first rule's ``CONSTR-LEVEL`` as an integer (:func:`parse_int_literal`), and its text as spelled minus
    #: surrounding whitespace, so an absent level (both ``None``) is told from one no integer states.
    level: int | None = None
    level_text: str | None = None
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class DataTypeMapInfo:
    """One DATA-TYPE-MAP entry: an application-type path paired with the implementation-type path it reduces to."""

    application_ref: str
    implementation_ref: str


@dataclass
class DataTypeMappingSetInfo:
    """One DATA-TYPE-MAPPING-SET: the application<->implementation reduction table the type-name normalization reads."""

    path: str
    name: str
    maps: list[DataTypeMapInfo]
    #: The set's ``DESC``. Defaulted so a hand-built info without it still constructs.
    description: str = ""
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


# ---------------------------------------------------------------------------
# Interface element content (SENDER-RECEIVER-INTERFACE, CLIENT-SERVER-INTERFACE)
#
# Raw TYPE-TREF paths and DIRECTION strings: resolving and reducing them is arxml_import's map_interfaces.
# ---------------------------------------------------------------------------


@dataclass
class SRDataElementInfo:
    """One VARIABLE-DATA-PROTOTYPE inside a SENDER-RECEIVER-INTERFACE's DATA-ELEMENTS block.

    ``init_ref`` is the AUTOSAR path this element's own ``INIT-VALUE/CONSTANT-REFERENCE/CONSTANT-REF`` names, or
    None when the element declares no init value; left raw, like every other ref.

    ``init_unreadable`` separates the two ways ``init_ref`` is None: no INIT-VALUE at all (False), or one this
    reader could not follow (True, already skip-logged). The merge keeps the two apart, so an element that
    declares nothing and one whose declaration was not read are never one element.
    """

    name: str
    type_ref: str
    init_ref: str | None = None
    init_unreadable: bool = False
    #: Carried into ``DataElement.description``.
    description: str = ""
    #: The ``SW-IMPL-POLICY`` and ``SW-CALIBRATION-ACCESS`` of the element's first
    #: ``SW-DATA-DEF-PROPS-CONDITIONAL``, each the literal as spelled minus surrounding whitespace, ``None`` when
    #: absent.
    sw_impl_policy: str | None = None
    sw_calibration_access: str | None = None
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class SRInterfaceInfo:
    """One SENDER-RECEIVER-INTERFACE. Maps to SWCraft `sender_receiver`."""

    path: str
    name: str
    description: str
    data_elements: list[SRDataElementInfo]
    #: The ``IS-SERVICE`` text as spelled minus surrounding XML whitespace (:func:`declared_text`), ``None`` when
    #: absent; the mapper parses it.
    is_service: str | None = None
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class CSArgumentInfo:
    """One ARGUMENT-DATA-PROTOTYPE of a CLIENT-SERVER-OPERATION; `direction` is the raw IN/OUT/INOUT."""

    name: str
    type_ref: str
    direction: str
    #: Carried into ``CSArgument.description``.
    description: str = ""
    #: The ``SERVER-ARGUMENT-IMPL-POLICY`` literal as spelled minus surrounding whitespace, ``None`` when absent.
    #: No model field holds it: the mapper compares it with what the writer's output means for the argument.
    server_argument_impl_policy: str | None = None
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class CSOperationInfo:
    """One CLIENT-SERVER-OPERATION: a named operation with a list of typed, directional arguments."""

    name: str
    arguments: list[CSArgumentInfo]
    #: Carried into ``CSOperation.description``.
    description: str = ""
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class CSInterfaceInfo:
    """One CLIENT-SERVER-INTERFACE. Maps to SWCraft `client_server`."""

    path: str
    name: str
    description: str
    operations: list[CSOperationInfo]
    #: The ``IS-SERVICE`` text, as on :class:`SRInterfaceInfo`.
    is_service: str | None = None
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


# ---------------------------------------------------------------------------
# SWC element content (ports, runnables, events)
#
# Raw *-INTERFACE-TREF and START-ON-EVENT-REF paths, the raw ARXML tag as `kind`: what maps, what chain-skips and
# what has no SWCraft equivalent is arxml_import's map_swcs. Every kind is captured whether or not it maps.
# ---------------------------------------------------------------------------


def com_spec_block(block_tag: str | None, com_spec_tag: str) -> str:
    """The block a port com-spec sits in: *block_tag*, or the one its kind sits in when a hand-built record states none.

    A sender's com-spec is provided, a receiver's required. The one spelling of that default, which the port-init
    key, the report key of a port-level ``INIT-VALUE`` line and the merge's ordinal must agree on. It lives here,
    beside the records it reads, because ``registry`` and ``merge`` share the import package's first stage and
    neither imports the other.
    """
    return block_tag or ("PROVIDED-COM-SPECS" if "SENDER" in com_spec_tag else "REQUIRED-COM-SPECS")


@dataclass
class PortComSpecInitInfo:
    """One port COM-SPEC's INIT-VALUE, as declared -- not as resolved.

    ``constant_ref`` is the path the COM-SPEC's ``INIT-VALUE/CONSTANT-REFERENCE/CONSTANT-REF`` names. ``value``
    is the value specification written out in place, read as an element's constant is
    (``read_value_specification``): SWCraft's own writer writes a port's init value that way.
    ``unreadable_reason`` is why neither was read, naming the inner tags found under INIT-VALUE. **Exactly one of
    the three is set**: the entry exists only because an INIT-VALUE is there, and one this importer cannot read
    is a skip-with-reason, never a silent pass.
    """

    port_path: str
    com_spec_tag: str
    data_element_ref: str | None
    constant_ref: str | None
    unreadable_reason: str | None = None
    #: The block the com-spec sits in, ``PROVIDED-COM-SPECS`` or ``REQUIRED-COM-SPECS`` -- the second half of the
    #: report key ``({port}/{block}, INIT-VALUE)``. ``""`` on a hand-built info, which the key derives from the
    #: kind.
    block_tag: str = ""
    #: The value written in place, when the INIT-VALUE holds a value specification other than a
    #: CONSTANT-REFERENCE and it was read.
    value: ConstantValue | None = None
    #: The com-spec's index among every child of its block, the one :attr:`DataElementComSpecInfo.position`
    #: records, so an outcome decided from this INIT-VALUE is bound to this com-spec alone. ``0`` on a hand-built
    #: info.
    position: int = 0
    #: The port's own index among every child of its owner's ``PORTS`` (:attr:`SwcPortInfo.position`): two ports
    #: of one owner with one ``SHORT-NAME`` share a path, and this keeps an outcome decided from one of them off
    #: the other. ``0`` on a hand-built info.
    port_position: int = 0


@dataclass
class DataElementComSpecInfo:
    """One sender or receiver com-spec of a port, as declared.

    Read for every ``NONQUEUED-``/``QUEUED-SENDER-``/``RECEIVER-COM-SPEC`` in the port's ``PROVIDED-COM-SPECS`` or
    ``REQUIRED-COM-SPECS``. ``texts`` holds every direct child in the AUTOSAR namespace that is a leaf **and holds
    text**, keyed by its tag, its text minus the XML whitespace around it (:data:`NUMBER_PADDING`, never
    ``str.strip()``'s Unicode set, which would read a no-break-space-padded value as the number inside); of a tag
    repeated against the schema the first is kept. An empty leaf (``<QUEUE-LENGTH/>``) states no value and has no
    entry; its tag is still one of ``ComSpecInfo.child_tags``. Nothing is parsed here.

    ``filter_is_silent`` is ``True`` when the com-spec has no ``FILTER``, or one whose only child is
    ``DATA-FILTER-TYPE`` ``ALWAYS`` -- *no filtering is performed*, which is what no filter means -- and
    ``False`` for any other filter. The equivalence holds on a ``NONQUEUED-RECEIVER-COM-SPEC`` alone, the one kind
    both licensed schemas give a ``FILTER``; on another kind any ``FILTER`` is an unread child.
    """

    com_spec_tag: str
    data_element_ref: str | None
    texts: dict[str, str] = field(default_factory=dict)
    filter_is_silent: bool = True
    #: The block the com-spec sits in, ``PROVIDED-COM-SPECS`` or ``REQUIRED-COM-SPECS``: a com-spec in the other
    #: side's block is not the port's, and the mapper carries no value from it. ``""`` on a hand-built info, read
    #: as the port's own block.
    block_tag: str = ""
    #: The com-spec's index among every child of its block, counted as :attr:`PortComSpecInitInfo.position`
    #: counts it. ``0`` on a hand-built info.
    position: int = 0


@dataclass
class ServerComSpecInfo:
    """One ``SERVER-COM-SPEC`` of a port's ``PROVIDED-COM-SPECS``.

    Read for one comparison and written into nothing: the writer emits every server com-spec with a queue length
    of 1, so the importer reports any other source queue length as a loss. ``operation_ref`` is the
    ``OPERATION-REF`` path read raw and ``queue_length`` the ``QUEUE-LENGTH`` text minus surrounding whitespace --
    ``None`` when either is absent. Nothing is parsed here.
    """

    operation_ref: str | None
    queue_length: str | None


@dataclass
class ClientComSpecInfo:
    """One ``CLIENT-COM-SPEC`` of a port's ``REQUIRED-COM-SPECS``.

    Read for one judgement and written into nothing: the writer emits one client com-spec per operation of the
    port's interface (or per operation an external interface stub lists), so the importer reports one naming no
    such operation, and a second for one operation, as not carried. ``operation_ref`` is the ``OPERATION-REF``
    path read raw; ``None`` when absent.
    """

    operation_ref: str | None


@dataclass
class ComSpecInfo:
    """One com-spec of a port, whatever its kind, as its shape.

    ``block_tag`` is ``PROVIDED-COM-SPECS`` or ``REQUIRED-COM-SPECS``, ``tag`` the com-spec's own kind,
    ``child_tags`` the tag of every direct child in document order and ``attributes`` the local name of every
    attribute it carries. The values are **this** com-spec's: ``data`` is set on each of the four sender/receiver
    kinds, ``server`` on a ``SERVER-COM-SPEC`` of the provided block and ``client`` on a ``CLIENT-COM-SPEC`` of the
    required block, read in the one walk that reads the shape, so a shape and its values are never paired by
    position.
    """

    block_tag: str
    tag: str
    child_tags: tuple[str, ...] = ()
    attributes: tuple[str, ...] = ()
    data: DataElementComSpecInfo | None = None
    server: ServerComSpecInfo | None = None
    client: ClientComSpecInfo | None = None
    #: The local name of every direct child **outside** the AUTOSAR namespace, in document order (each also in
    #: ``child_tags``): none is read as a value.
    foreign_child_tags: tuple[str, ...] = ()


@dataclass
class SwcPortInfo:
    """One P-PORT-PROTOTYPE / R-PORT-PROTOTYPE / PR-PORT-PROTOTYPE inside a SWC's PORTS block.

    `kind` is the raw ARXML tag; `interface_ref` is whichever *-INTERFACE-TREF that kind carries
    (PR -> PROVIDED-INTERFACE-TREF, arbitrarily: PR ports have no SWCraft equivalent and are always skipped)."""

    path: str
    name: str
    kind: str
    interface_ref: str | None
    description: str
    # One entry per NONQUEUED-SENDER-/RECEIVER-COM-SPEC on this port that carries an INIT-VALUE.
    com_spec_inits: list[PortComSpecInitInfo] = field(default_factory=list)
    # Every SERVER-COM-SPEC of the port's PROVIDED-COM-SPECS, in source order.
    server_com_specs: list[ServerComSpecInfo] = field(default_factory=list)
    # Every sender/receiver com-spec of the port, in source order.
    data_element_com_specs: list[DataElementComSpecInfo] = field(default_factory=list)
    # Every com-spec of either block, of every kind, as its shape, in document order.
    com_spec_shapes: list[ComSpecInfo] = field(default_factory=list)
    # The port's index among every child of its owner's PORTS, the identity a sibling of the same SHORT-NAME (and
    # so of the same `path`) does not share. 0 on a hand-built info.
    position: int = 0
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class SwcAccessInfo:
    """One access point of a runnable.

    A VARIABLE-ACCESS inside DATA-RECEIVE-POINT-BY-ARGUMENTS / DATA-RECEIVE-POINT-BY-VALUES / DATA-SEND-POINTS /
    DATA-READ-ACCESSS / DATA-WRITE-ACCESSS, or a SYNCHRONOUS- or ASYNCHRONOUS-SERVER-CALL-POINT inside
    SERVER-CALL-POINTS. `kind` is the raw *container* tag, which decides `reads`/`writes`/`calls` and the `by`
    form; `tag` is the element's own tag, one of `_ACCESS_CONTAINERS[kind]`, which tells a synchronous call point
    from an asynchronous one inside the same SERVER-CALL-POINTS container.
    `port_ref` / `target_ref` are the raw PORT-PROTOTYPE-REF (CONTEXT-R-PORT-REF for a call) and
    TARGET-DATA-PROTOTYPE-REF (TARGET-REQUIRED-OPERATION-REF) paths; the mapper resolves them. `name` is the
    access SHORT-NAME."""

    path: str
    name: str
    kind: str
    tag: str
    port_ref: str | None
    target_ref: str | None
    #: A call point's ``TIMEOUT`` text minus surrounding XML white space, ``None`` when the point states none.
    timeout_text: str | None = None
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class SwcResultPointInfo:
    """One ``ASYNCHRONOUS-SERVER-CALL-RESULT-POINT`` of a runnable.

    ``path`` is ``{runnable}/{SHORT-NAME}``, the path a returns event's ``EVENT-SOURCE-REF`` names; ``tag`` the
    element's own tag. ``call_point_ref`` is the ``ASYNCHRONOUS-SERVER-CALL-POINT-REF`` text as written and
    ``call_point_dest`` its ``DEST``, each ``None`` when absent. Which call point it names, and whether it becomes a
    poll or a ``call_returned`` event's result point, is the mapper's to decide.
    """

    path: str
    name: str
    tag: str
    call_point_ref: str | None = None
    call_point_dest: str | None = None


@dataclass
class SwcLocalAccessInfo:
    """One ``VARIABLE-ACCESS`` of a runnable's two local-variable containers.

    Kept apart from :class:`SwcAccessInfo`, whose every reader resolves a **port**: a local access names a
    variable of its own behaviour instead. ``container`` is the raw container tag (it decides ``reads_variables``
    or ``writes_variables``), ``tag`` the element's own tag. ``reference_forms`` is the local tag of every AUTOSAR
    child of the access's ``ACCESSED-VARIABLE``, in document order: ``AUTOSAR-VARIABLE-REF`` is an
    ``xsd:sequence`` of three optional children at both versions, not a choice, so the mapper judges every form
    the export states. ``variable_ref`` is the ``LOCAL-VARIABLE-REF`` text as written, ``None`` when there is
    none; ``scope`` the ``SCOPE`` literal minus surrounding XML white space, ``None`` when absent -- the model
    holds no scope, and the reader has already reported a stated one. ``name`` is the access ``SHORT-NAME``.
    """

    path: str
    name: str
    container: str
    tag: str
    reference_forms: tuple[str, ...] = ()
    variable_ref: str | None = None
    scope: str | None = None
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class SwcRunnableInfo:
    """One RUNNABLE-ENTITY inside a SWC's internal behavior RUNNABLES block.

    `path` is one segment deeper than the owning SWC's path (prefixed by the SWC-INTERNAL-BEHAVIOR's own
    SHORT-NAME, see `_behavior_path`), the real AUTOSAR path `_index_named_element` would assign it. `accesses`
    holds the access containers' entries in document order.

    `can_be_invoked_concurrently` is the runnable's ``CAN-BE-INVOKED-CONCURRENTLY``: ``True`` or ``False`` for
    the xsd:boolean spellings ``true``/``1`` and ``false``/``0``, ``None`` when absent or any other text -- the
    mapper decides what an absent value means. `unreadable_concurrency` tells the two ``None``s apart: the text
    minus surrounding whitespace when present and not an xsd:boolean, ``None`` otherwise.

    `unreadable_min_start_interval` does the same for `min_start_interval`: the ``MINIMUM-START-INTERVAL`` text
    as written when present and :func:`parse_float_literal` reads no finite number from it, so the mapper never
    writes an unreadable text as an absent element's 0.

    `symbol` is the runnable's ``SYMBOL`` **as written**, surrounding whitespace included, ``""`` for a present
    but empty element and ``None`` for an absent one; the reader judges nothing about it."""

    path: str
    name: str
    min_start_interval: float | None
    description: str
    accesses: list[SwcAccessInfo] = field(default_factory=list)
    can_be_invoked_concurrently: bool | None = None
    unreadable_concurrency: str | None = None
    symbol: str | None = None
    unreadable_min_start_interval: str | None = None
    #: The ``READ-LOCAL-VARIABLES`` and ``WRITTEN-LOCAL-VARIABLES`` entries, in document order across the two
    #: containers (:func:`_read_runnable_local_accesses`) -- never in :attr:`accesses`, whose mapper resolves
    #: ports.
    local_accesses: list[SwcLocalAccessInfo] = field(default_factory=list)
    #: Every reference of the ``CAN-ENTER-EXCLUSIVE-AREA-REFS`` and ``RUNS-INSIDE-EXCLUSIVE-AREA-REFS`` wrappers,
    #: in document order across the two (:func:`_read_runnable_area_refs`).
    area_refs: list[SwcAreaRefInfo] = field(default_factory=list)
    #: Every ``ASYNCHRONOUS-SERVER-CALL-RESULT-POINT`` of the runnable, in document order
    #: (:func:`_read_runnable_result_points`).
    result_points: list[SwcResultPointInfo] = field(default_factory=list)
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class SwcAreaRefInfo:
    """One reference of a runnable's two exclusive area wrappers.

    ``role`` is the raw wrapper tag, ``CAN-ENTER-EXCLUSIVE-AREA-REFS`` or ``RUNS-INSIDE-EXCLUSIVE-AREA-REFS``
    (``ExecutableEntity``'s ``canEnterExclusiveArea`` and ``runsInsideExclusiveArea``), and ``tag`` the
    reference's own tag. ``ref`` is the reference text as written (``""`` for an empty element) and ``dest`` its
    ``DEST``, ``None`` when absent. A reference has no ``SHORT-NAME``: ``path`` is its runnable's, the key every
    line about it is recorded at, so :meth:`SkipLog.first_at` on a runnable's path can answer a reference's line
    while the runnable is kept; no caller asks it about a runnable's path.
    """

    path: str
    role: str
    tag: str
    ref: str
    dest: str | None


@dataclass
class SwcExclusiveAreaInfo:
    """One ``EXCLUSIVE-AREA`` of a behaviour's ``EXCLUSIVE-AREAS``.

    ``path`` is ``{behaviour}/{SHORT-NAME}``: the wrapper carries no ``SHORT-NAME``, so an area is a direct child
    of the behaviour's name space, the path a ``CAN-ENTER-`` / ``RUNS-INSIDE-EXCLUSIVE-AREA-REF`` names.
    ``description`` is the first ``DESC`` paragraph. Nothing else an area holds is carried: the documentation
    group, a ``DESC`` not carried exactly and ``ADMIN-DATA`` are the index's lines, and a ``VARIATION-POINT`` or
    any other child is :func:`_read_swc_exclusive_areas`' line.
    """

    path: str
    name: str
    description: str = ""
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class SwcVariableInfo:
    """One ``VARIABLE-DATA-PROTOTYPE`` of a behaviour's inter-runnable variable wrappers.

    ``role`` is the raw wrapper tag, ``EXPLICIT-INTER-RUNNABLE-VARIABLES`` or ``IMPLICIT-INTER-RUNNABLE-VARIABLES``
    (``[TPS_SWCT_01052]``'s two roles), which decides the variable's ``access``. ``path`` is
    ``{behaviour}/{SHORT-NAME}``, the path a ``LOCAL-VARIABLE-REF`` names. ``type_ref`` / ``type_dest`` are the
    ``TYPE-TREF`` text and its ``DEST``, raw. The initial value is read as a port com-spec's is
    (:func:`_read_port_init_value`): exactly one of ``init_constant_ref``, ``init_value`` and ``init_unreadable``
    is set when the variable declares an ``INIT-VALUE``, none when it declares none. ``sw_impl_policy`` and
    ``sw_calibration_access`` are the first ``SW-DATA-DEF-PROPS-CONDITIONAL``'s literals minus surrounding white
    space, ``None`` when absent; the model carries the calibration access and no policy, and the reader has
    already reported a stated one.
    """

    path: str
    name: str
    role: str
    type_ref: str
    type_dest: str | None
    description: str = ""
    init_constant_ref: str | None = None
    init_value: ConstantValue | None = None
    init_unreadable: str | None = None
    sw_impl_policy: str | None = None
    sw_calibration_access: str | None = None
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class DisabledModeInfo:
    """One ``DISABLED-MODE-IREF`` of an event, its three references raw.

    ``context_port_ref`` is bound by the mapper to one of the component's own ports by exact path; the two mode
    references are carried verbatim, because the model declares no mode-switch interface to resolve them against.
    Each is ``None`` when absent.
    """

    context_port_ref: str | None
    mode_group_ref: str | None
    mode_ref: str | None


@dataclass
class SwcEventInfo:
    """One TIMING-EVENT / INIT-EVENT / OPERATION-INVOKED-EVENT / DATA-RECEIVED-EVENT of a SWC's internal behavior.

    `kind` is the raw ARXML tag; `runnable_ref` is the raw START-ON-EVENT-REF path, matched by exact path because
    runnable names are only unique per SWC; `period` is only populated for TIMING-EVENT.

    `context_port_ref` / `target_operation_ref` are the ``CONTEXT-P-PORT-REF`` and
    ``TARGET-PROVIDED-OPERATION-REF`` paths, read at the event's **own** ``OPERATION-IREF`` child and only for an
    OPERATION-INVOKED-EVENT -- `None` for every other kind and for an absent reference."""

    path: str
    name: str
    kind: str
    runnable_ref: str | None
    period: float | None
    context_port_ref: str | None = None
    target_operation_ref: str | None = None
    #: Every ``DISABLED-MODE-IREFS/DISABLED-MODE-IREF`` of the event, in source order, read for every kind.
    disabled_modes: list[DisabledModeInfo] = field(default_factory=list)
    #: The ``PERIOD`` text as written when the element is present and :func:`parse_float_literal` reads no finite
    #: number from it, ``None`` otherwise -- what tells an unreadable period from an absent one.
    unreadable_period: str | None = None
    #: A DATA-RECEIVED-EVENT's ``DATA-IREF``, read at the event's **own** ``DATA-IREF`` child
    #: (:func:`_read_data_iref`): the raw ``CONTEXT-R-PORT-REF`` path and its ``DEST``, and the raw
    #: ``TARGET-DATA-ELEMENT-REF`` path; ``None`` for every other kind and for an absent reference.
    context_r_port_ref: str | None = None
    context_r_port_dest: str | None = None
    target_data_element_ref: str | None = None
    #: An ASYNCHRONOUS-SERVER-CALL-RETURNS-EVENT's ``EVENT-SOURCE-REF`` text as written and its ``DEST`` -- the
    #: result point whose return starts the runnable; ``None`` for every other kind and for an absent reference.
    event_source_ref: str | None = None
    event_source_dest: str | None = None
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass(frozen=True)
class PortApiOptionInfo:
    """One ``PORT-API-OPTION`` of a component's first ``SWC-INTERNAL-BEHAVIOR``, as raw facts.

    SWCraft carries no port API option and the writer writes none; the mapper decides which line a source option
    gets once the component's ports are decided. The reader captures what that decision reads:

    - ``container_path`` -- ``{behaviour}/PORT-API-OPTIONS``, the key of an option without a ``PORT-REF``;
    - ``port_ref`` / ``port_ref_dest`` -- the first ``PORT-REF``'s text **as written** (``""`` for an empty
      element) and its ``DEST``; ``None`` when the option has none;
    - ``referenced_kinds`` -- the tag of every port of the component whose path is ``port_ref`` exactly;
    - ``child_tags`` -- every child element's tag, in document order; one outside the AUTOSAR namespace keeps its
      namespace (``{namespace}LOCAL``), so it is never read as a ``PORT-REF`` or a flag;
    - ``stated_attributes`` -- every attribute but a ``PORT-REF``'s ``DEST``, as ``(element tag, attribute)``;
    - ``enable_take_address`` / ``indirect_api`` -- each flag element's text as written, one per occurrence.
    """

    container_path: str
    port_ref: str | None
    port_ref_dest: str | None
    referenced_kinds: tuple[str, ...]
    child_tags: tuple[str, ...]
    stated_attributes: tuple[tuple[str, str], ...]
    enable_take_address: tuple[str, ...]
    indirect_api: tuple[str, ...]


@dataclass
class SwcInfo:
    """One APPLICATION-SW-COMPONENT-TYPE, mapped to SWCraft `swc/{group}/`.

    The importer derives `group` (the immediate parent AR-PACKAGE short-name) from `path`.

    `swcraft_markers` holds the `SD` data of the writer's own `ADMIN-DATA/SDGS/SDG GID="SWCRAFT"` marker group on
    this component's SWC-INTERNAL-BEHAVIOR, keyed by each `SD`'s own `GID` (`{"ACCESS-POINTS": "explicit"}` for an
    access-aware SWCraft export). It is a *capability* signal and no part of the model: it tells an export that
    says "this runnable accesses nothing" from one that cannot say anything at all. Empty for every export that
    carries no such group.
    """

    path: str
    name: str
    description: str
    ports: list[SwcPortInfo]
    runnables: list[SwcRunnableInfo]
    events: list[SwcEventInfo]
    swcraft_markers: dict[str, str] = field(default_factory=dict)
    #: Every ``DATA-TYPE-MAPPING-REF`` this component's SWC-INTERNAL-BEHAVIOR declares, in source order, as the
    #: export spelled it: ``swc.data_type_mappings`` is an ordered list and the export's order is the only one.
    data_type_mapping_refs: list[str] = field(default_factory=list)
    #: The behaviour's ``HANDLE-TERMINATION-AND-RESTART`` as the export spelled it -- one of the schema's three
    #: literals (``arxml_version.HANDLE_TERMINATION_AND_RESTART_LITERALS``' values) -- or ``None`` when the element
    #: is absent or carries a literal outside the three, which :func:`_read_handle_termination_and_restart` has
    #: then recorded as a skip entry.
    handle_termination_and_restart: str | None = None
    #: The ``SHORT-NAME`` of the first ``SWC-INTERNAL-BEHAVIOR`` as spelled, ``None`` when the component has none.
    behavior_name: str | None = None
    #: Every ``PORT-API-OPTION`` of the first behaviour, in document order.
    port_api_options: list[PortApiOptionInfo] = field(default_factory=list)
    #: Every inter-runnable variable of the first behaviour, the explicit wrapper's then the implicit one's, each
    #: in document order (:func:`_read_swc_variables`).
    variables: list[SwcVariableInfo] = field(default_factory=list)
    #: Every exclusive area of the first behaviour, in document order (:func:`_read_swc_exclusive_areas`).
    exclusive_areas: list[SwcExclusiveAreaInfo] = field(default_factory=list)
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


# ---------------------------------------------------------------------------
# Composition, prototype, and connector element content
#
# Raw CONTEXT-COMPONENT-REF / TARGET-*-PORT-REF / OUTER-PORT-REF paths: resolving them against the hierarchy is
# arxml_import's map_compositions. `ConnectorPortRef` does not distinguish "provider" from "requester" beyond
# which raw field it was read from: the importer takes orientation from each resolved port's actual P/R kind,
# never from the IREF tag.
# ---------------------------------------------------------------------------


@dataclass
class ComponentPrototypeInfo:
    """One SW-COMPONENT-PROTOTYPE inside a composition's COMPONENTS block: a named instance of a component type.

    The type is a leaf SWC or a nested composition; `type_ref` is resolved by the importer, not here.
    `dest` is the ``TYPE-TREF``'s ``DEST`` attribute, read verbatim. It is not derivable from `type_ref`: a
    reference into a package the export does not carry resolves against nothing, and the importer writes both
    strings onto an external stub so the exporter reproduces the reference exactly; a wrong ``DEST`` would be
    XSD-valid and dangling in the target toolchain."""

    path: str
    name: str
    type_ref: str
    dest: str
    #: The prototype's ``DESC``, carried into ``CompositionMember.description``.
    description: str = ""
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class ConnectorPortRef:
    """One (component-instance ref, type-level port ref) pair read from one connector endpoint.

    `component_ref` is the path of the SW-COMPONENT-PROTOTYPE the port lives on (an instance inside the SAME
    composition as the owning connector); `port_ref` is the type-level port path on whatever type that prototype
    instantiates -- not an instance-qualified path, matching how PROVIDER-IREF/REQUESTER-IREF/
    INNER-PORT-IREF/OUTER-PORT-REF reference ports in AUTOSAR."""

    component_ref: str | None
    port_ref: str | None
    #: The target port reference's ``DEST`` attribute, verbatim; ``None`` when the reference or the attribute is
    #: absent. An end on an external component stub mints the stub's port from it, so it is read, never inferred:
    #: the writer's own ``DEST`` is fixed by the instance-ref wrapper and would silently rewrite the export.
    dest: str | None = None
    #: The direction the end's own element states -- ``provide`` for ``PROVIDER-IREF`` and a
    #: ``P-PORT-IN-COMPOSITION-INSTANCE-REF`` wrapper, ``require`` for ``REQUESTER-IREF`` and an ``R-`` wrapper,
    #: ``None`` where no end was read. The importer checks ``dest`` against it before minting a stub's port.
    stated_direction: str | None = None


@dataclass
class AssemblyConnectorInfo:
    """One ASSEMBLY-SW-CONNECTOR: connects two component-instance ports within one composition.

    `provider`/`requester` are read from PROVIDER-IREF/REQUESTER-IREF; the naming is kept for traceability only and
    is never trusted for orientation."""

    path: str
    name: str
    provider: ConnectorPortRef
    requester: ConnectorPortRef
    #: Carried into ``Connector.description``.
    description: str = ""
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class DelegationConnectorInfo:
    """One DELEGATION-SW-CONNECTOR: a boundary port of the composition itself (`outer_port_ref`) to `inner`."""

    path: str
    name: str
    inner: ConnectorPortRef
    outer_port_ref: str | None
    #: Carried into ``Delegation.description``.
    description: str = ""
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None


@dataclass
class CompositionInfo:
    """One COMPOSITION-SW-COMPONENT-TYPE: boundary ports, instantiated prototypes and its own connectors.

    Composition nesting in AUTOSAR is instantiation-based (a prototype's TYPE-TREF pointing at another
    composition), not XML-nesting-based: every COMPOSITION-SW-COMPONENT-TYPE is a sibling top-level ELEMENTS
    entry, so `ImportModel.compositions` is a flat list."""

    path: str
    name: str
    description: str
    ports: list[SwcPortInfo]
    prototypes: list[ComponentPrototypeInfo]
    assembly_connectors: list[AssemblyConnectorInfo]
    delegation_connectors: list[DelegationConnectorInfo]
    #: The first ``LONG-NAME/L-4`` text, exactly as held, blank included; ``None`` when the composition has no
    #: ``LONG-NAME`` (:func:`extract_long_name`). A present one becomes the composition's ``title``.
    long_name: str | None = None
    #: The element's ``UUID`` attribute as written, ``None`` when absent or empty (:func:`source_uuid`).
    uuid: str | None = None
    #: Its ``PORTS``, ``COMPONENTS`` and ``CONNECTORS`` blocks in the order the file writes them; empty when built
    #: by hand, read then as the schema's order. Two declarations of one name in two blocks keep the earlier one.
    block_order: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# SWC-TIMING content (the execution-time budgets)
#
# The records keep the ARXML shape -- raw reference paths, the EXECUTION-TIME-TYPE literal as written, a MAXIMUM
# as its two integers -- and swc_mapping decides which shape becomes a runnable's `wcet` and `wcet_type` and which
# is a skip. The reader judges nothing about a budget.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MultidimensionalTimeInfo:
    """One ``MAXIMUM`` or ``MINIMUM`` of a timing constraint: its ``CSE-CODE`` and ``CSE-CODE-FACTOR``.

    ``cse_code`` is the ``CSE-CODE`` read by its own lexical space, ``xsd:unsignedInt`` (:func:`_read_cse_code`),
    ``None`` when absent or no ``unsignedInt``; ``code_text`` is the text as written. ``cse_factor`` is the
    ``CSE-CODE-FACTOR`` read by the ``AR:INTEGER`` grammar (``parse_int_literal(grammar="integer")``), ``None``
    when absent or no integer spelling; ``factor_text`` the text as written. ``factor_overflow`` is
    ``"positive"`` or ``"negative"`` when the text **is** an integer spelling CPython could not convert or write
    back (beyond the interpreter's digit limit), never read as unreadable: the mapper skips a positive one as too
    large and a negative one as not positive.
    ``factor_radix_source`` is the factor's hexadecimal, octal or binary spelling as written (stripped), ``None``
    for a decimal one, so the import report can say the radix was dropped.
    """

    cse_code: int | None
    code_text: str | None
    cse_factor: int | None
    factor_text: str | None
    factor_overflow: Literal["positive", "negative"] | None = None
    factor_radix_source: str | None = None


@dataclass(frozen=True)
class TimingConstraintInfo:
    """One child of an ``SWC-TIMING``'s ``TIMING-REQUIREMENTS`` or ``TIMING-GUARANTEES``.

    ``kind`` is the constraint's own tag and ``role`` the container it sits in (``requirement`` or
    ``guarantee``, TPS GST R4.3.0 Table E.69, R4.2.2 Table E.64). The remaining fields are read for an
    ``EXECUTION-TIME-CONSTRAINT`` only: ``executable_ref`` and ``executable_dest`` the ``EXECUTABLE-REF`` text and
    its ``DEST``, ``execution_time_type`` the stripped ``EXECUTION-TIME-TYPE`` token, ``maximum`` and ``minimum``,
    ``scoping`` the members present among ``TIMING-CONDITION-REF`` (R4.3.0 only), ``COMPONENT-IREF`` and
    ``VARIATION-POINT`` in that order -- each changes what the maximum means -- and ``uncarried`` the
    ``(tag, reason)`` of every identifiable or traceable child the model holds nowhere (``DESC`` with text,
    ``CATEGORY``, ``TRACE-REFS``).
    """

    path: str
    name: str
    kind: str
    role: Literal["requirement", "guarantee"]
    executable_ref: str | None = None
    executable_dest: str | None = None
    execution_time_type: str | None = None
    maximum: MultidimensionalTimeInfo | None = None
    minimum: MultidimensionalTimeInfo | None = None
    scoping: tuple[str, ...] = ()
    uncarried: tuple[tuple[str, str], ...] = ()


@dataclass
class SwcTimingInfo:
    """One ``SWC-TIMING``: its ``BEHAVIOR-REF`` and ``COMPONENT-REF`` as written and its constraints.

    ``variation_point`` is whether the ``SWC-TIMING`` itself carries a ``VARIATION-POINT`` (every budget under it
    is then variant-conditional). ``constraints`` holds the children of ``TIMING-GUARANTEES`` and
    ``TIMING-REQUIREMENTS`` in document order. Everything else the element holds is reported by
    :func:`read_swc_timing`.
    """

    path: str
    name: str
    behavior_ref: str | None
    component_ref: str | None
    variation_point: bool
    constraints: list[TimingConstraintInfo]


# ---------------------------------------------------------------------------
# CONSTANT-SPECIFICATION content (the init values)
#
# A value tree with the record members' SHORT-LABELs kept but not interpreted; map_interfaces shapes one against
# a declared SWCraft type.
# ---------------------------------------------------------------------------


class ValueForm(StrEnum):
    """The value specification a leaf was read from.

    Recorded so the importer can judge a leaf's form against the type the file declares for its prototype
    (``[constr_1221]``, ``[constr_1225]``, ``[constr_1385]``, ``[constr_1284]``); never part of the value itself.
    """

    #: ``APPLICATION-VALUE-SPECIFICATION``: its one ``SW-VALUES-PHYS/V`` or ``VT``.
    APPLICATION = "application"
    #: ``NUMERICAL-VALUE-SPECIFICATION``: its ``VALUE``.
    NUMERICAL = "numerical"
    #: ``TEXT-VALUE-SPECIFICATION``: its ``VALUE``.
    TEXT = "text"


@dataclass
class ConstantScalar:
    """A leaf value of an application, numerical or text value specification.

    It is APPLICATION-VALUE-SPECIFICATION's single ``SW-VALUE-CONT/SW-VALUES-PHYS/V`` or ``VT``,
    NUMERICAL-VALUE-SPECIFICATION's ``VALUE``, or TEXT-VALUE-SPECIFICATION's ``VALUE``.

    ``value`` is a **number** for a ``V`` and a numerical ``VALUE``, and the **text as written** (a ``str``) for a
    ``VT`` and a text ``VALUE`` -- both are verbatim strings in the schemas, so a text is never trimmed and never
    read as a number. A number is already lexically normalized: ``0xFF`` and ``0377`` (octal) are read as the int
    255, and the source radix is not preserved.

    ``radix_source`` is the raw hexadecimal, octal or binary spelling the value was read from, or None when the
    export wrote it in decimal, so the loss is *reported* rather than hidden: the import report renders one line
    per element whose init lands in a committed interface at a leaf written as a number. An enum-typed leaf is
    written as the literal's name and gets no line. Nothing reads it to re-spell a value; the normalization is
    one-way.
    """

    value: int | float | str
    radix_source: str | None = None
    #: The value specification's own ``SHORT-LABEL`` as spelled, ``None`` when it has none. Not compared: two
    #: values are equal whatever they are labelled.
    label: str | None = field(default=None, compare=False)
    #: The value specification the leaf was read from. Not compared: one number written in the numerical and in
    #: the application form is one value, and the importer judges the form against the leaf's type.
    form: ValueForm = field(default=ValueForm.NUMERICAL, compare=False)
    #: The path an application value's ``SW-VALUE-CONT/UNIT-REF`` names, as written; ``None`` when it states none,
    #: and always ``None`` for the other two forms. Not compared: a value's unit is its type's, and the importer
    #: names a value unit that is not.
    unit_ref: str | None = field(default=None, compare=False)


@dataclass
class ConstantArray:
    """ARRAY-VALUE-SPECIFICATION: its ``ELEMENTS`` children, in document order."""

    members: list[ConstantValue]
    #: The specification's own ``SHORT-LABEL`` (:attr:`ConstantScalar.label`).
    label: str | None = field(default=None, compare=False)


@dataclass
class ConstantRecordField:
    """One RECORD-VALUE-SPECIFICATION member.

    ``label`` is its SHORT-LABEL where it has one. AUTOSAR makes it optional and a written one need not repeat the
    declared field name, so it is recorded and **not** used for matching: position is the only total rule."""

    label: str | None
    value: ConstantValue


@dataclass
class ConstantRecord:
    """RECORD-VALUE-SPECIFICATION: its ``FIELDS`` children, in document order."""

    fields: list[ConstantRecordField]
    #: The specification's own ``SHORT-LABEL`` (:attr:`ConstantScalar.label`).
    label: str | None = field(default=None, compare=False)


#: One value specification: a scalar, an array or a record, which may nest. :func:`read_value_specification`
#: descends with no depth bound of its own, so a tree past CPython's recursion limit raises instead of being read
#: (see :func:`_read_constant_scalar`).
ConstantValue = ConstantScalar | ConstantArray | ConstantRecord


@dataclass
class ConstantSpecInfo:
    """One CONSTANT-SPECIFICATION.

    Exactly one of ``value`` / ``unreadable_reason`` is set. A shape this reader does not read is neither an
    exception nor a silent None: the reason travels with the constant so whoever dereferences it can report a
    skip naming the real cause, and the data element then imports without its init rather than with a guessed
    one."""

    path: str
    name: str
    value: ConstantValue | None
    unreadable_reason: str | None


@dataclass
class ImportModel:
    """The XML slice this reader extracts from one ARXML file."""

    source_path: str
    # Every AR-PACKAGE path encountered during the walk, in depth-first document order, independent of the
    # `packages` selection (see read_arxml).
    packages: list[str] = field(default_factory=list)
    # AUTOSAR short-name path -> RawElement, for every recognized, selected element (and every named descendant of
    # one) in the file.
    path_index: dict[str, RawElement] = field(default_factory=dict)
    skip_log: SkipLog = field(default_factory=SkipLog)
    sw_base_types: list[SwBaseTypeInfo] = field(default_factory=list)
    impl_data_types: list[ImplDataTypeInfo] = field(default_factory=list)
    app_primitive_data_types: list[AppPrimitiveDataTypeInfo] = field(default_factory=list)
    app_record_data_types: list[AppRecordDataTypeInfo] = field(default_factory=list)
    app_array_data_types: list[AppArrayDataTypeInfo] = field(default_factory=list)
    compu_methods: list[CompuMethodInfo] = field(default_factory=list)
    # Read for the application type's `unit` and `range`, resolved by path.
    units: list[UnitInfo] = field(default_factory=list)
    data_constrs: list[DataConstrInfo] = field(default_factory=list)
    data_type_mapping_sets: list[DataTypeMappingSetInfo] = field(default_factory=list)
    sr_interfaces: list[SRInterfaceInfo] = field(default_factory=list)
    cs_interfaces: list[CSInterfaceInfo] = field(default_factory=list)
    swcs: list[SwcInfo] = field(default_factory=list)
    compositions: list[CompositionInfo] = field(default_factory=list)
    # A constant is not an SWCraft element; it is read so an INIT-VALUE reference can be dereferenced.
    constant_specs: list[ConstantSpecInfo] = field(default_factory=list)
    # The runnables' execution-time budgets.
    swc_timings: list[SwcTimingInfo] = field(default_factory=list)
    # The basename of the XSD the root's `xsi:schemaLocation` names, exactly as the file writes it
    # (`AUTOSAR_4-2-2.xsd`, `AUTOSAR_00051.xsd`, ...), or None when the attribute is absent or selects no token. A
    # LABEL carried to the import report's citations, never a version branch.
    declared_schema: str | None = None
    # Whether the file carries at least one VARIATION-POINT in the AUTOSAR
    # namespace. A variant-rich file may repeat a shortName ([TPS_GST_00251]:
    # [constr_2508] is substituted by [constr_2512]), and SWCraft binds no
    # variant, so a duplicate name in such a file is not cited as a defect.
    variant_rich: bool = False
    #: AUTOSAR path -> the non-empty ``UUID`` of every indexed element whose tag a reader reads into a record
    #: carrying it (``reporting.UUID_CARRYING_TAGS``), in document order. The importer reports each value the
    #: model it writes does not hold (``arxml_import/identities.py``); the reader reports every other ``UUID``.
    source_uuids: dict[str, str] = field(default_factory=dict)
    #: AUTOSAR path -> every declaration at it, in document order, where the declarations belong to two different
    #: lists of one component or composition that their mappers read straight from the container (ports, members,
    #: connectors, the internal behaviour). :attr:`path_index` holds the first; each is judged and walked like any
    #: element, and no line is recorded for the repeat: which one the model holds is the mapper's decision, so
    #: the report says it there. :attr:`source_uuids` holds the first ``UUID`` stated by one of them.
    shared_paths: dict[str, list[RawElement]] = field(default_factory=dict)

    def declarations_at(self, path: str) -> list[RawElement]:
        """Return every declaration at *path* in document order: the indexed one, and any other one sharing it."""
        if path in self.shared_paths:
            return self.shared_paths[path]
        raw = self.path_index.get(path)
        return [raw] if raw is not None else []

    @property
    def declared_release(self) -> ArxmlVersion | None:
        """The release SWCraft writes whose schema file :attr:`declared_schema` names, else ``None``.

        ``None`` means *no release SWCraft writes*: :attr:`declared_schema` says whether the file named another
        schema or none at all.
        """
        return release_of_schema_filename(self.declared_schema)


TYPE_TREF = ar_tag("TYPE-TREF")
VARIABLE_DATA_PROTOTYPE = ar_tag("VARIABLE-DATA-PROTOTYPE")
INIT_VALUE = ar_tag("INIT-VALUE")
CONSTANT_REFERENCE = ar_tag("CONSTANT-REFERENCE")
SYMBOL = ar_tag("SYMBOL")
SW_CALIBRATION_ACCESS = ar_tag("SW-CALIBRATION-ACCESS")


def phys_limit_bounds_nothing(text: str, interval: str | None, side: str) -> bool:
    """Whether a ``PHYS-CONSTRS`` limit is infinite on its own *side*.

    Its own side's infinite spelling (:func:`is_infinite_limit`) under any interval, or ``INTERVAL-TYPE="INFINITE"``
    whatever number it holds: ``INFINITE`` states that the limit is infinite, so the number beside it bounds
    nothing. Two texts are never this, under any interval, and keep the *cannot read as a number* line: the other
    side's infinite spelling, which admits no value, and ``NaN`` (any case, padding aside), which is no number --
    so ``INFINITE`` over ``NaN`` is unreadable here, where a value type's ``INTERNAL-CONSTRS`` reads it as absent.
    The import carries every other such limit as the absent bound and names it in the report's *Represented in
    another form* block.
    """
    if is_infinite_limit(text, OTHER_LIMIT[side]) or text.strip(NUMBER_PADDING).upper() == "NAN":
        return False
    return interval == "INFINITE" or is_infinite_limit(text, side)


@dataclass(frozen=True)
class PhysLimit:
    """One ``PHYS-CONSTRS`` limit of a :class:`DataConstrInfo`'s first rule, as this reader read it.

    *side* is ``LOWER-LIMIT`` or ``UPPER-LIMIT``; *text* the limit as spelled minus surrounding whitespace
    (``None`` when absent), *value* the model value that holds it exactly (``None`` when none does), and
    *interval_type* its ``INTERVAL-TYPE`` (``None`` when unstated). The names spell the ARXML source.
    """

    side: str
    text: str | None
    value: int | float | None
    interval_type: str | None

    @property
    def bounds_nothing(self) -> bool:
        """Stated and infinite on its own side: :func:`phys_limit_bounds_nothing`."""
        return self.text is not None and phys_limit_bounds_nothing(self.text, self.interval_type, self.side)


class PhysLimits(NamedTuple):
    """The two :class:`PhysLimit` of one constraint (:func:`phys_limits`), lower first."""

    lower_limit: PhysLimit
    upper_limit: PhysLimit


def phys_limits(constr: DataConstrInfo) -> PhysLimits:
    """*constr*'s two ``PHYS-CONSTRS`` limits: the one place the side, text, value and interval are paired."""
    return PhysLimits(
        lower_limit=PhysLimit("LOWER-LIMIT", constr.phys_lower_text, constr.phys_lower, constr.phys_lower_interval),
        upper_limit=PhysLimit("UPPER-LIMIT", constr.phys_upper_text, constr.phys_upper, constr.phys_upper_interval),
    )
