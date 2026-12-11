"""The readers of data types, compu methods, units, constraints, mapping sets, interfaces and constants.

The value-specification readers live here too, because a port's own init value is read by them.
"""

from __future__ import annotations

import math
import sys
import xml.etree.ElementTree as ET
from decimal import Decimal

from swcraft_tools.arxml_reader.model import (
    CONSTANT_REFERENCE,
    ELEMENTS,
    INIT_VALUE,
    SHORT_NAME,
    SW_CALIBRATION_ACCESS,
    SYMBOL,
    TYPE_TREF,
    VARIABLE_DATA_PROTOTYPE,
    AppArrayDataTypeInfo,
    AppPrimitiveDataTypeInfo,
    AppRecordDataTypeInfo,
    CompuMethodInfo,
    CompuRationalScaleInfo,
    CompuScaleInfo,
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
    DataTypeMapInfo,
    DataTypeMappingSetInfo,
    ImplDataTypeInfo,
    ImplSubElementInfo,
    RawElement,
    RecordElementInfo,
    SkipCategory,
    SkipLog,
    SRDataElementInfo,
    SRInterfaceInfo,
    SwBaseTypeInfo,
    UnitInfo,
    ValueForm,
    ar_tag,
    local_tag,
    phys_limit_bounds_nothing,
    source_uuid,
)
from swcraft_tools.arxml_reader.number_grammar import (
    INTEGER_SPELLING,
    NUMBER_PADDING,
    REAL_SPELLING,
    NumberGrammar,
    declared_text,
    integer_digits,
    parse_exact_number,
    parse_int_literal,
    stated_decimal,
    stripped_spelling,
    writable_as_decimal,
)
from swcraft_tools.arxml_reader.reporting import (
    ARRAY_ELEMENT_DESC_REASON,
    CATEGORY,
    DESC_FORM,
    SW_DATA_DEF_PROPS,
    SW_DATA_DEF_PROPS_CONDITIONAL,
    SW_DATA_DEF_PROPS_VARIANTS,
    SW_IMPL_POLICY,
    extract_description,
    in_autosar_namespace,
    report_application_errors,
    report_closed_table,
    report_conditional,
    report_constr_level,
    report_linear_scale_short_label,
    report_possible_error_refs,
    report_scale_short_label,
    report_text_form,
    report_uncarried_description,
    report_unread_child,
)

_BASE_TYPE_SIZE = ar_tag("BASE-TYPE-SIZE")
_BASE_TYPE_ENCODING = ar_tag("BASE-TYPE-ENCODING")
_NATIVE_DECLARATION = ar_tag("NATIVE-DECLARATION")
_BYTE_ORDER = ar_tag("BYTE-ORDER")
_MEM_ALIGNMENT = ar_tag("MEM-ALIGNMENT")
_BASE_TYPE_REF = ar_tag("BASE-TYPE-REF")
_IMPLEMENTATION_DATA_TYPE_REF = ar_tag("IMPLEMENTATION-DATA-TYPE-REF")
_COMPU_METHOD_REF = ar_tag("COMPU-METHOD-REF")
_SUB_ELEMENTS = ar_tag("SUB-ELEMENTS")
_IMPLEMENTATION_DATA_TYPE_ELEMENT = ar_tag("IMPLEMENTATION-DATA-TYPE-ELEMENT")
_ARRAY_SIZE = ar_tag("ARRAY-SIZE")
_ARRAY_SIZE_SEMANTICS = ar_tag("ARRAY-SIZE-SEMANTICS")
_ARRAY_SIZE_HANDLING = ar_tag("ARRAY-SIZE-HANDLING")
_SW_POINTER_TARGET_PROPS = ar_tag("SW-POINTER-TARGET-PROPS")
_TARGET_CATEGORY = ar_tag("TARGET-CATEGORY")
_APPLICATION_RECORD_ELEMENT = ar_tag("APPLICATION-RECORD-ELEMENT")
_ELEMENT = ar_tag("ELEMENT")
_MAX_NUMBER_OF_ELEMENTS = ar_tag("MAX-NUMBER-OF-ELEMENTS")
_COMPU_INTERNAL_TO_PHYS = ar_tag("COMPU-INTERNAL-TO-PHYS")
_COMPU_SCALES = ar_tag("COMPU-SCALES")
_COMPU_SCALE = ar_tag("COMPU-SCALE")
_LOWER_LIMIT = ar_tag("LOWER-LIMIT")
_COMPU_CONST = ar_tag("COMPU-CONST")
_VT = ar_tag("VT")
# --- The application primitive's own three properties -----------------------
_UNIT_REF = ar_tag("UNIT-REF")
_DATA_CONSTR_REF = ar_tag("DATA-CONSTR-REF")
_DISPLAY_NAME = ar_tag("DISPLAY-NAME")
_DATA_CONSTR_RULES = ar_tag("DATA-CONSTR-RULES")
_DATA_CONSTR_RULE = ar_tag("DATA-CONSTR-RULE")
_PHYS_CONSTRS = ar_tag("PHYS-CONSTRS")
_INTERNAL_CONSTRS = ar_tag("INTERNAL-CONSTRS")
_UPPER_LIMIT = ar_tag("UPPER-LIMIT")
_COMPU_RATIONAL_COEFFS = ar_tag("COMPU-RATIONAL-COEFFS")
_COMPU_NUMERATOR = ar_tag("COMPU-NUMERATOR")
_COMPU_DENOMINATOR = ar_tag("COMPU-DENOMINATOR")
# --- What decides whether a form is created as an element -------------------
_COMPU_PHYS_TO_INTERNAL = ar_tag("COMPU-PHYS-TO-INTERNAL")
#: A ``UNIT``'s relation to the SI system and its dimension (``group UNIT``), none of which a ``unit`` element
#: holds: a unit stating one is not created.
_UNIT_SI_RELATION = tuple(ar_tag(tag) for tag in ("FACTOR-SI-TO-UNIT", "OFFSET-SI-TO-UNIT", "PHYSICAL-DIMENSION-REF"))
_V = ar_tag("V")

#: The ``SW-DATA-DEF-PROPS-CONDITIONAL`` children of an ``APPLICATION-PRIMITIVE-DATA-TYPE`` the model **does**
#: hold -- the unit, the conversion and the range. Every other child (``INVALID-VALUE``, ``SW-CALIBRATION-ACCESS``,
#: ``DISPLAY-FORMAT``, ...) is reported by :func:`read_app_primitive_data_type` under its own tag; the set names
#: what IS modelled so a property a later release defines is reported too.
_MODELLED_APPLICATION_PROPERTIES = frozenset({"COMPU-METHOD-REF", "UNIT-REF", "DATA-CONSTR-REF"})
_DATA_TYPE_MAPS = ar_tag("DATA-TYPE-MAPS")
_POSSIBLE_ERROR_REFS = ar_tag("POSSIBLE-ERROR-REFS")
_CONSTR_LEVEL = ar_tag("CONSTR-LEVEL")
_DATA_TYPE_MAP = ar_tag("DATA-TYPE-MAP")
_APPLICATION_DATA_TYPE_REF = ar_tag("APPLICATION-DATA-TYPE-REF")

# --- Interface element content ----------------------------------------------
_DATA_ELEMENTS = ar_tag("DATA-ELEMENTS")
_CONSTANT_REF = ar_tag("CONSTANT-REF")
_OPERATIONS = ar_tag("OPERATIONS")
_CLIENT_SERVER_OPERATION = ar_tag("CLIENT-SERVER-OPERATION")
_ARGUMENTS = ar_tag("ARGUMENTS")
_ARGUMENT_DATA_PROTOTYPE = ar_tag("ARGUMENT-DATA-PROTOTYPE")
_DIRECTION = ar_tag("DIRECTION")
# --- The four behavioural values ---------------------------------------------
_IS_SERVICE = ar_tag("IS-SERVICE")
_SERVER_ARGUMENT_IMPL_POLICY = ar_tag("SERVER-ARGUMENT-IMPL-POLICY")


def find_sw_data_def_props_conditional(node: ET.Element) -> ET.Element | None:
    """Descend SW-DATA-DEF-PROPS/SW-DATA-DEF-PROPS-VARIANTS to the first SW-DATA-DEF-PROPS-CONDITIONAL."""
    props = node.find(SW_DATA_DEF_PROPS)
    if props is None:
        return None
    variants = props.find(SW_DATA_DEF_PROPS_VARIANTS)
    if variants is None:
        return None
    return variants.find(SW_DATA_DEF_PROPS_CONDITIONAL)


def read_sw_base_type(entry: RawElement, skip_log: SkipLog) -> SwBaseTypeInfo:
    del skip_log  # uniform dispatch signature (see _TYPED_ELEMENT_READERS); unused here
    node = entry.node
    size_text = node.findtext(_BASE_TYPE_SIZE)
    return SwBaseTypeInfo(
        path=entry.path,
        name=node.findtext(SHORT_NAME) or "",
        size=parse_int_literal(size_text, grammar="positive-integer"),
        # Not stripped: these two reach a written model field and the writer writes each as the model holds it,
        # so each is carried as the export wrote it. The merge comparison strips both for itself.
        encoding=node.findtext(_BASE_TYPE_ENCODING) or "",
        native_declaration=node.findtext(_NATIVE_DECLARATION) or "",
        description=entry.description,
        # Read for the merge comparison alone (see SwBaseTypeInfo). None for an absent child keeps "the export
        # does not say" distinct from "the export says nothing".
        byte_order=declared_text(node, _BYTE_ORDER),
        mem_alignment=declared_text(node, _MEM_ALIGNMENT),
        category=declared_text(node, CATEGORY),
        uuid=source_uuid(node),
    )


#: The children of ``SW-POINTER-TARGET-PROPS`` and of its target's conditional
#: that :class:`ImplDataTypeInfo` reads into a field of its own; every other
#: child is inventoried by tag in ``pointer_target_qualifiers``.
_READ_POINTER_TARGET_PROPS = frozenset({"TARGET-CATEGORY", "SW-DATA-DEF-PROPS"})
_READ_POINTER_TARGET_CONDITIONAL = frozenset(
    {"IMPLEMENTATION-DATA-TYPE-REF", "BASE-TYPE-REF", "SW-POINTER-TARGET-PROPS"}
)


def _read_impl_sub_elements(
    node: ET.Element,
    *,
    array_path: str | None = None,
    skip_log: SkipLog | None = None,
    type_path: str | None = None,
) -> tuple[ImplSubElementInfo, ...]:
    """The direct ``SUB-ELEMENTS`` of *node*, in order, each read at its own node.

    Given *array_path* and *skip_log* (an ``ARRAY``'s), each element's ``DESC`` is reported in the same walk: an
    array's one element is written as the array's ``element_name``, not as a model element, so its text has no
    field to land in.

    Given *type_path* and *skip_log*, each element's closed table and ``SW-DATA-DEF-PROPS`` are judged at
    ``{type_path}/{element}`` (:func:`report_closed_table`, :func:`report_conditional`). A nested element is
    not read, and not judged.
    """
    container = node.find(_SUB_ELEMENTS)
    if container is None:
        return ()
    subs: list[ImplSubElementInfo] = []
    for element in container.findall(_IMPLEMENTATION_DATA_TYPE_ELEMENT):
        cond = find_sw_data_def_props_conditional(element)
        nested = element.find(_SUB_ELEMENTS)
        name = element.findtext(SHORT_NAME) or ""
        description = extract_description(element)
        if type_path is not None and skip_log is not None:
            element_path = f"{type_path}/{name}"
            report_closed_table(element, element_path, "IMPLEMENTATION-DATA-TYPE-ELEMENT", skip_log)
            report_conditional(element, element_path, "IMPLEMENTATION-DATA-TYPE-ELEMENT", skip_log)
        if array_path is not None and skip_log is not None:
            report_uncarried_description(description, f"{array_path}/{name}", ARRAY_ELEMENT_DESC_REASON, skip_log)
        subs.append(
            ImplSubElementInfo(
                name=name,
                category=declared_text(element, CATEGORY) or "",
                impl_type_ref=cond.findtext(_IMPLEMENTATION_DATA_TYPE_REF) if cond is not None else None,
                base_type_ref=cond.findtext(_BASE_TYPE_REF) if cond is not None else None,
                array_size=parse_int_literal(element.findtext(_ARRAY_SIZE), grammar="formula"),
                array_size_semantics=declared_text(element, _ARRAY_SIZE_SEMANTICS),
                array_size_handling=declared_text(element, _ARRAY_SIZE_HANDLING),
                nested_sub_elements=0 if nested is None else len(nested.findall(_IMPLEMENTATION_DATA_TYPE_ELEMENT)),
                description=description,
                uuid=source_uuid(element),
            )
        )
    return tuple(subs)


def read_impl_data_type(entry: RawElement, skip_log: SkipLog) -> ImplDataTypeInfo:
    node = entry.node
    cond = find_sw_data_def_props_conditional(node)
    base_type_ref = cond.findtext(_BASE_TYPE_REF) if cond is not None else None
    impl_type_ref = cond.findtext(_IMPLEMENTATION_DATA_TYPE_REF) if cond is not None else None
    # A DATA_REFERENCE's target props. `findtext` above reads direct children only, so the target's own
    # reference inside SW-POINTER-TARGET-PROPS never reaches `impl_type_ref`.
    target_props = cond.find(_SW_POINTER_TARGET_PROPS) if cond is not None else None
    target_category: str | None = None
    target_ref: str | None = None
    target_base_ref: str | None = None
    target_nested = False
    qualifiers: list[str] = []
    if target_props is not None:
        target_category = declared_text(target_props, _TARGET_CATEGORY)
        target_cond = find_sw_data_def_props_conditional(target_props)
        if target_cond is not None:
            target_ref = target_cond.findtext(_IMPLEMENTATION_DATA_TYPE_REF)
            target_base_ref = target_cond.findtext(_BASE_TYPE_REF)
            target_nested = target_cond.find(_SW_POINTER_TARGET_PROPS) is not None
            qualifiers.extend(
                tag
                for tag in (local_tag(child.tag) for child in target_cond)
                if tag not in _READ_POINTER_TARGET_CONDITIONAL
            )
        qualifiers.extend(
            tag for tag in (local_tag(child.tag) for child in target_props) if tag not in _READ_POINTER_TARGET_PROPS
        )
    category = declared_text(node, CATEGORY) or ""
    # The type's closed table and its data definition's; the elements' below.
    report_closed_table(node, entry.path, "IMPLEMENTATION-DATA-TYPE", skip_log)
    report_conditional(node, entry.path, "IMPLEMENTATION-DATA-TYPE", skip_log)
    array_path = entry.path if category == "ARRAY" else None
    sub_elements = _read_impl_sub_elements(node, array_path=array_path, skip_log=skip_log, type_path=entry.path)
    return ImplDataTypeInfo(
        path=entry.path,
        name=node.findtext(SHORT_NAME) or "",
        # Stripped: the merge comparison reads it back and an exporter's indentation is not a category.
        category=category,
        base_type_ref=base_type_ref,
        impl_type_ref=impl_type_ref,
        description=entry.description,
        sub_elements=sub_elements,
        pointer_target_category=target_category,
        pointer_target_ref=target_ref,
        pointer_target_base_type_ref=target_base_ref,
        pointer_target_nested=target_nested,
        pointer_target_qualifiers=tuple(qualifiers),
        data_constr_ref=cond.findtext(_DATA_CONSTR_REF) if cond is not None else None,
        compu_method_ref=cond.findtext(_COMPU_METHOD_REF) if cond is not None else None,
        uuid=source_uuid(node),
    )


def read_app_primitive_data_type(entry: RawElement, skip_log: SkipLog) -> AppPrimitiveDataTypeInfo:
    """Read one APPLICATION-PRIMITIVE-DATA-TYPE, and report what it carries that the model does not hold.

    The three references the model holds are read into the record; every other child of the element's own
    ``SW-DATA-DEF-PROPS-CONDITIONAL`` gets a skip entry under its own tag, so ``DISPLAY-FORMAT``,
    ``SW-CALIBRATION-ACCESS`` and ``INVALID-VALUE`` are named rather than dropped in silence. The type itself is
    still imported: what is reported is the property, not the element.

    The ``CATEGORY`` is read and **not** reported here: both kinds are re-exported ``VALUE``, and the importer
    notes a differing category on the element it writes; that note does not reach a bare primitive collapsed onto
    its same-name implementation twin, which is written as no element. It is not a skip entry, because that would
    be ``import component``'s lossy-import refusal and the element is not lost.

    What this does **not** reach: a second ``SW-DATA-DEF-PROPS-CONDITIONAL``.
    :func:`find_sw_data_def_props_conditional` reads the first only, so a property inside a later variant is
    neither read nor reported here.
    """
    node = entry.node
    # Stripped, as the base type's and the implementation type's are.
    category = declared_text(node, CATEGORY) or ""
    cond = find_sw_data_def_props_conditional(node)
    if cond is None:
        return AppPrimitiveDataTypeInfo(
            path=entry.path,
            name=node.findtext(SHORT_NAME) or "",
            compu_method_ref=None,
            description=entry.description,
            category=category,
            uuid=source_uuid(node),
        )
    # A further conditional and an attribute of the first are family F3's and the unread-attribute site's; the
    # children are this site's, keyed at `{type}/SW-DATA-DEF-PROPS`.
    report_conditional(node, entry.path, "APPLICATION-PRIMITIVE-DATA-TYPE", skip_log)
    for child in list(cond):
        tag = local_tag(child.tag)
        if tag in _MODELLED_APPLICATION_PROPERTIES:
            continue
        skip_log.record(
            path=f"{entry.path}/SW-DATA-DEF-PROPS",
            tag=tag,
            reason=(
                f"{tag} on an APPLICATION-PRIMITIVE-DATA-TYPE has no SWCraft representation -- "
                "the type is imported with its unit, conversion and range, and this property is "
                "not imported or preserved"
            ),
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )
    return AppPrimitiveDataTypeInfo(
        path=entry.path,
        name=node.findtext(SHORT_NAME) or "",
        compu_method_ref=cond.findtext(_COMPU_METHOD_REF),
        description=entry.description,
        unit_ref=cond.findtext(_UNIT_REF),
        data_constr_ref=cond.findtext(_DATA_CONSTR_REF),
        category=category,
        uuid=source_uuid(node),
    )


def read_unit(entry: RawElement, skip_log: SkipLog) -> UnitInfo:
    del skip_log  # uniform dispatch signature (see _TYPED_ELEMENT_READERS); unused here
    node = entry.node
    return UnitInfo(
        path=entry.path,
        name=node.findtext(SHORT_NAME) or "",
        # Read raw, never through `declared_text`: the writer writes the text back exactly. `None` (no
        # DISPLAY-NAME: the SHORT-NAME is the unit) stays distinct from `""` (a deliberately blank unit).
        display_name=node.findtext(_DISPLAY_NAME),
        description=entry.description,
        si_relation=tuple(
            (local_tag(tag), (node.findtext(tag) or "").strip(NUMBER_PADDING))
            for tag in _UNIT_SI_RELATION
            if node.find(tag) is not None
        ),
        uuid=source_uuid(node),
    )


def read_data_constr(entry: RawElement, skip_log: SkipLog) -> DataConstrInfo:
    node = entry.node
    rules_el = node.find(_DATA_CONSTR_RULES)
    rules = rules_el.findall(_DATA_CONSTR_RULE) if rules_el is not None else []
    # Every rule's CONSTR-LEVEL is family F9 and its closed table is judged, keyed at
    # `{constraint}/DATA-CONSTR-RULES`; a second rule's content is the mapper's note.
    for rule in rules:
        if rule.find(_CONSTR_LEVEL) is not None:
            report_constr_level(entry.path, skip_log)
        report_closed_table(rule, f"{entry.path}/DATA-CONSTR-RULES", "DATA-CONSTR-RULE", skip_log)
    internal_constrs = tuple((rule, internal) for rule in rules for internal in rule.findall(_INTERNAL_CONSTRS))
    first_internal = rules[0].find(_INTERNAL_CONSTRS) if rules else None
    first_phys = rules[0].find(_PHYS_CONSTRS) if rules else None
    level_text = rules[0].findtext(_CONSTR_LEVEL) if rules else None
    internal_texts: dict[str, str | None] = {"LOWER-LIMIT": None, "UPPER-LIMIT": None}
    internal_intervals: dict[str, str | None] = {"LOWER-LIMIT": None, "UPPER-LIMIT": None}
    internal_other: list[str] = []
    if first_internal is not None:
        for child in first_internal:
            if not in_autosar_namespace(child):
                continue
            tag = local_tag(child.tag)
            if tag in internal_texts and internal_texts[tag] is None:
                internal_texts[tag] = (child.text or "").strip(NUMBER_PADDING)
                interval = child.get("INTERVAL-TYPE")
                internal_intervals[tag] = interval.strip(NUMBER_PADDING) if interval is not None else None
            else:
                internal_other.append(tag)
    lower: int | float | None = None
    upper: int | float | None = None
    texts: dict[str, str | None] = {"LOWER-LIMIT": None, "UPPER-LIMIT": None}
    intervals: dict[str, str | None] = {"LOWER-LIMIT": None, "UPPER-LIMIT": None}
    unreadable: set[str] = set()
    inexact: set[str] = set()
    if first_phys is not None:
        for tag, label in ((_LOWER_LIMIT, "LOWER-LIMIT"), (_UPPER_LIMIT, "UPPER-LIMIT")):
            text = first_phys.findtext(tag)
            texts[label] = None if text is None else text.strip(NUMBER_PADDING)
            intervals[label] = _interval_type(first_phys, tag)
            if text is not None and phys_limit_bounds_nothing(text, intervals[label], label):
                # Its own side's infinity, or `INFINITE`: the absent limit (the other side's is unreadable, below).
                continue
            value, no_exact_value = parse_exact_number(text, grammar="formula")
            if no_exact_value:
                # A finite number no model value holds exactly: see `DataConstrInfo.inexact_limits`.
                inexact.add(label)
            elif value is None and text is not None and text.strip(NUMBER_PADDING):
                # Declared and unparsable, not the same fact as absent: `DataConstrInfo.unreadable_limits`.
                unreadable.add(label)
            elif tag == _LOWER_LIMIT:
                lower = value
            else:
                upper = value
    return DataConstrInfo(
        path=entry.path,
        name=node.findtext(SHORT_NAME) or "",
        phys_lower=lower,
        phys_upper=upper,
        rule_count=len(rules),
        description=entry.description,
        unreadable_limits=frozenset(unreadable),
        inexact_limits=frozenset(inexact),
        phys_lower_text=texts["LOWER-LIMIT"],
        phys_upper_text=texts["UPPER-LIMIT"],
        phys_lower_interval=intervals["LOWER-LIMIT"],
        phys_upper_interval=intervals["UPPER-LIMIT"],
        phys_present=first_phys is not None and any(in_autosar_namespace(child) for child in first_phys),
        internal_present=first_internal is not None,
        internal_lower_text=internal_texts["LOWER-LIMIT"],
        internal_upper_text=internal_texts["UPPER-LIMIT"],
        internal_lower_interval=internal_intervals["LOWER-LIMIT"],
        internal_upper_interval=internal_intervals["UPPER-LIMIT"],
        internal_other_tags=tuple(internal_other),
        internal_constrs=internal_constrs,
        level=parse_int_literal(level_text, grammar="integer"),
        level_text=None if level_text is None else level_text.strip(NUMBER_PADDING),
        uuid=source_uuid(node),
    )


def read_app_record_data_type(entry: RawElement, skip_log: SkipLog) -> AppRecordDataTypeInfo:
    del skip_log  # uniform dispatch signature (see _TYPED_ELEMENT_READERS); unused here
    node = entry.node
    elements: list[RecordElementInfo] = []
    elements_el = node.find(ELEMENTS)
    if elements_el is not None:
        for el in elements_el.findall(_APPLICATION_RECORD_ELEMENT):
            elements.append(
                RecordElementInfo(
                    name=el.findtext(SHORT_NAME) or "",
                    type_ref=el.findtext(TYPE_TREF) or "",
                    description=extract_description(el),
                    uuid=source_uuid(el),
                )
            )
    return AppRecordDataTypeInfo(
        path=entry.path,
        name=node.findtext(SHORT_NAME) or "",
        elements=elements,
        description=entry.description,
        uuid=source_uuid(node),
    )


def read_app_array_data_type(entry: RawElement, skip_log: SkipLog) -> AppArrayDataTypeInfo:
    node = entry.node
    element_el = node.find(_ELEMENT)
    element_type_ref = ""
    max_number_of_elements = None
    if element_el is not None:
        # The ELEMENT is no model element (the array holds its type and length only), so its `DESC` is reported.
        report_uncarried_description(
            extract_description(element_el),
            f"{entry.path}/{element_el.findtext(SHORT_NAME) or ''}",
            ARRAY_ELEMENT_DESC_REASON,
            skip_log,
        )
        element_type_ref = element_el.findtext(TYPE_TREF) or ""
        max_text = element_el.findtext(_MAX_NUMBER_OF_ELEMENTS)
        if max_text is not None:
            max_number_of_elements = parse_int_literal(max_text, grammar="formula")
    return AppArrayDataTypeInfo(
        path=entry.path,
        name=node.findtext(SHORT_NAME) or "",
        element_type_ref=element_type_ref,
        max_number_of_elements=max_number_of_elements,
        description=entry.description,
        uuid=source_uuid(node),
    )


def _interval_type(scale: ET.Element, tag: str) -> str | None:
    """The ``INTERVAL-TYPE`` attribute of *scale*'s *tag* limit, stripped, or ``None`` when absent."""
    limit = scale.find(tag)
    value = limit.get("INTERVAL-TYPE") if limit is not None else None
    return None if value is None else value.strip(NUMBER_PADDING)


def _compu_coefficients(scale: ET.Element, tag: str) -> tuple[str, ...]:
    """One ``COMPU-NUMERATOR`` / ``COMPU-DENOMINATOR``'s ``V`` texts, verbatim."""
    coeffs = scale.find(_COMPU_RATIONAL_COEFFS)
    if coeffs is None:
        return ()
    polynomial = coeffs.find(tag)
    if polynomial is None:
        return ()
    return tuple((v.text or "").strip(NUMBER_PADDING) for v in polynomial.findall(_V))


def read_compu_method(entry: RawElement, skip_log: SkipLog) -> CompuMethodInfo:
    node = entry.node
    category = node.findtext(CATEGORY) or ""
    scales: list[CompuScaleInfo] = []
    rational_scales: list[CompuRationalScaleInfo] = []
    # One walk of `COMPU-INTERNAL-TO-PHYS/COMPU-SCALES/COMPU-SCALE` whatever the category; the branches below
    # differ only in what they read off the scales.
    c2p_el = node.find(_COMPU_INTERNAL_TO_PHYS)
    all_scales_el = c2p_el.find(_COMPU_SCALES) if c2p_el is not None else None
    raw_scales = all_scales_el.findall(_COMPU_SCALE) if all_scales_el is not None else []
    scale_count = len(raw_scales)
    # A scale is no referrable, so what it holds is keyed at `{compu method}/COMPU-INTERNAL-TO-PHYS`.
    scale_key = f"{entry.path}/COMPU-INTERNAL-TO-PHYS"
    for scale in raw_scales:
        report_closed_table(scale, scale_key, "COMPU-SCALE", skip_log)
        label = scale.findtext(_SHORT_LABEL)
        # The content the other category reads is not read by this one: a
        # LINEAR scale's COMPU-CONST, a TEXTTABLE scale's COMPU-RATIONAL-COEFFS.
        foreign = scale.find(_COMPU_RATIONAL_COEFFS if category == "TEXTTABLE" else _COMPU_CONST)
        if foreign is not None:
            report_unread_child(foreign, scale_key, "COMPU-SCALE", set(), skip_log)
        if category != "TEXTTABLE":
            # A LINEAR scale's label (F10) and its DESC (F14): the writer writes the coefficients alone, so neither
            # comes back.
            if label is not None and label.strip(NUMBER_PADDING):
                if category == "LINEAR":
                    report_linear_scale_short_label(entry.path, skip_log)
                else:
                    report_scale_short_label(entry.path, category or "LINEAR", skip_log)
            report_text_form(
                scale,
                DESC_FORM,
                scale_key,
                skip_log,
                uncarried=f"DESC of a {category or 'LINEAR'} COMPU-SCALE not carried: SWCraft writes no description "
                "on the scale",
            )
        else:
            # The writer writes the literal (VT) as the label, so a label that says the same is carried by
            # equivalence and one that does not is F10.
            const_el = scale.find(_COMPU_CONST)
            literal = const_el.findtext(_VT) if const_el is not None else None
            if label is not None and label.strip(NUMBER_PADDING) != (literal or "").strip(NUMBER_PADDING):
                report_scale_short_label(entry.path, "TEXTTABLE", skip_log)
    if category != "TEXTTABLE":
        rational_scales = [
            CompuRationalScaleInfo(
                numerator=_compu_coefficients(scale, _COMPU_NUMERATOR),
                denominator=_compu_coefficients(scale, _COMPU_DENOMINATOR),
                lower_limit=declared_text(scale, _LOWER_LIMIT),
                lower_interval=_interval_type(scale, _LOWER_LIMIT),
                upper_limit=declared_text(scale, _UPPER_LIMIT),
                upper_interval=_interval_type(scale, _UPPER_LIMIT),
            )
            for scale in raw_scales
        ]
    else:
        for idx, scale in enumerate(raw_scales):
            lower_text = scale.findtext(_LOWER_LIMIT)
            const_el = scale.find(_COMPU_CONST)
            literal = const_el.findtext(_VT) if const_el is not None else None
            lower_value = parse_int_literal(lower_text, grammar="formula")
            if lower_value is not None and literal is not None:
                scales.append(
                    CompuScaleInfo(
                        value=lower_value,
                        literal=literal,
                        description=extract_description(scale, scale_key, skip_log),
                        upper_limit=declared_text(scale, _UPPER_LIMIT),
                        lower_interval=_interval_type(scale, _LOWER_LIMIT),
                        upper_interval=_interval_type(scale, _UPPER_LIMIT),
                        states_symbol=scale.find(SYMBOL) is not None,
                        short_label=scale.findtext(_SHORT_LABEL),
                    )
                )
            else:
                # Malformed COMPU-SCALE (unparseable/missing LOWER-LIMIT, or missing VT literal text): never
                # silently dropped, or the enum would import with fewer literals than the source defined.
                skip_log.record(
                    path=scale_key,
                    tag="COMPU-SCALE",
                    reason=(
                        f"malformed COMPU-SCALE [{idx}] (LOWER-LIMIT={lower_text!r}, "
                        f"VT={literal!r}) -- entry dropped, enum literal lost"
                    ),
                    category=SkipCategory.NOT_SUPPORTED,
                    effect="abort",
                )
    return CompuMethodInfo(
        path=entry.path,
        name=node.findtext(SHORT_NAME) or "",
        category=category,
        scales=scales,
        description=entry.description,
        rational_scales=rational_scales,
        scale_count=scale_count,
        unit_ref=node.findtext(_UNIT_REF),
        phys_to_internal=node.find(_COMPU_PHYS_TO_INTERNAL) is not None,
        uuid=source_uuid(node),
    )


def read_data_type_mapping_set(entry: RawElement, skip_log: SkipLog) -> DataTypeMappingSetInfo:
    node = entry.node
    maps: list[DataTypeMapInfo] = []
    maps_el = node.find(_DATA_TYPE_MAPS)
    if maps_el is not None:
        for idx, m in enumerate(maps_el.findall(_DATA_TYPE_MAP)):
            app_ref = m.findtext(_APPLICATION_DATA_TYPE_REF)
            impl_ref = m.findtext(_IMPLEMENTATION_DATA_TYPE_REF)
            missing = [
                side
                for side, ref in (("APPLICATION-DATA-TYPE-REF", app_ref), ("IMPLEMENTATION-DATA-TYPE-REF", impl_ref))
                if ref is None or not ref.strip()
            ]
            if missing or app_ref is None or impl_ref is None:
                # A map is a pair: with one side absent (or blank) it pairs nothing. Never dropped in silence: the
                # set is still read and this map is a skip entry, which `import component` refuses, because the
                # component would otherwise arrive without a pairing its exporter declared and leave a project
                # `check-model` and `generate arxml` refuse.
                skip_log.record(
                    path=f"{entry.path}/DATA-TYPE-MAPS",
                    tag="DATA-TYPE-MAP",
                    reason=(
                        f"a DATA-TYPE-MAP [{idx}] with no {' and no '.join(missing)} pairs nothing -- the map is "
                        "dropped"
                    ),
                    category=SkipCategory.NOT_SUPPORTED,
                    effect="abort",
                )
                continue
            maps.append(DataTypeMapInfo(application_ref=app_ref, implementation_ref=impl_ref))
    return DataTypeMappingSetInfo(
        path=entry.path,
        name=node.findtext(SHORT_NAME) or "",
        maps=maps,
        description=entry.description,
        uuid=source_uuid(node),
    )


def read_sr_interface(entry: RawElement, skip_log: SkipLog) -> SRInterfaceInfo:
    node = entry.node
    # The interface's closed table, and each data element's with its data definition's.
    report_closed_table(node, entry.path, "SENDER-RECEIVER-INTERFACE", skip_log)
    data_elements: list[SRDataElementInfo] = []
    des_el = node.find(_DATA_ELEMENTS)
    if des_el is not None:
        for vdp in des_el.findall(VARIABLE_DATA_PROTOTYPE):
            element_name = vdp.findtext(SHORT_NAME) or ""
            element_path = f"{entry.path}/{element_name}"
            report_closed_table(vdp, element_path, "VARIABLE-DATA-PROTOTYPE", skip_log)
            report_conditional(vdp, element_path, "VARIABLE-DATA-PROTOTYPE", skip_log)
            init_ref, init_reason = read_init_value_ref(vdp)
            if init_reason is not None:
                # The element still imports, without its init: the field is optional and a guessed init is not.
                # What must not happen is losing it in silence.
                skip_log.record(
                    path=element_path,
                    tag="INIT-VALUE",
                    reason=init_reason,
                    category=SkipCategory.NOT_SUPPORTED,
                    effect="abort",
                )
            conditional = find_sw_data_def_props_conditional(vdp)
            data_elements.append(
                SRDataElementInfo(
                    name=element_name,
                    type_ref=vdp.findtext(TYPE_TREF) or "",
                    init_ref=init_ref,
                    init_unreadable=init_reason is not None,
                    description=extract_description(vdp, element_path, skip_log),
                    sw_impl_policy=None if conditional is None else declared_text(conditional, SW_IMPL_POLICY),
                    sw_calibration_access=(
                        None if conditional is None else declared_text(conditional, SW_CALIBRATION_ACCESS)
                    ),
                    uuid=source_uuid(vdp),
                )
            )
    return SRInterfaceInfo(
        path=entry.path,
        name=node.findtext(SHORT_NAME) or "",
        description=entry.description,
        data_elements=data_elements,
        is_service=declared_text(node, _IS_SERVICE),
        uuid=source_uuid(node),
    )


def read_cs_interface(entry: RawElement, skip_log: SkipLog) -> CSInterfaceInfo:
    node = entry.node
    # The interface's and each argument's closed table, the application errors (F7) and each operation's
    # POSSIBLE-ERROR-REFS (F8).
    report_closed_table(node, entry.path, "CLIENT-SERVER-INTERFACE", skip_log)
    report_application_errors(node, entry.path, skip_log)
    operations: list[CSOperationInfo] = []
    ops_el = node.find(_OPERATIONS)
    if ops_el is not None:
        for op_el in ops_el.findall(_CLIENT_SERVER_OPERATION):
            operation_path = f"{entry.path}/{op_el.findtext(SHORT_NAME) or ''}"
            refs = op_el.find(_POSSIBLE_ERROR_REFS)
            if refs is not None and len(refs):
                report_possible_error_refs(operation_path, skip_log)
            arguments: list[CSArgumentInfo] = []
            args_el = op_el.find(_ARGUMENTS)
            if args_el is not None:
                for arg_el in args_el.findall(_ARGUMENT_DATA_PROTOTYPE):
                    argument_path = f"{operation_path}/{arg_el.findtext(SHORT_NAME) or ''}"
                    report_closed_table(arg_el, argument_path, "ARGUMENT-DATA-PROTOTYPE", skip_log)
                    report_conditional(arg_el, argument_path, "ARGUMENT-DATA-PROTOTYPE", skip_log)
                    arguments.append(
                        CSArgumentInfo(
                            name=arg_el.findtext(SHORT_NAME) or "",
                            type_ref=arg_el.findtext(TYPE_TREF) or "",
                            direction=arg_el.findtext(_DIRECTION) or "",
                            description=extract_description(arg_el, argument_path, skip_log),
                            server_argument_impl_policy=declared_text(arg_el, _SERVER_ARGUMENT_IMPL_POLICY),
                            uuid=source_uuid(arg_el),
                        )
                    )
            operations.append(
                CSOperationInfo(
                    name=op_el.findtext(SHORT_NAME) or "",
                    arguments=arguments,
                    description=extract_description(op_el, operation_path, skip_log),
                    uuid=source_uuid(op_el),
                )
            )
    return CSInterfaceInfo(
        path=entry.path,
        name=node.findtext(SHORT_NAME) or "",
        description=entry.description,
        operations=operations,
        is_service=declared_text(node, _IS_SERVICE),
        uuid=source_uuid(node),
    )


def parse_xsd_boolean(text: str | None) -> bool | None:
    """An ``xsd:boolean`` text as a bool: ``true``/``1`` and ``false``/``0``, or ``None``.

    XML's own white space (:data:`NUMBER_PADDING`) is stripped first; ``None`` for an absent element or any other
    text, so an unreadable value is never mistaken for ``false``.
    """
    if text is None:
        return None
    value = text.strip(NUMBER_PADDING)
    if value in ("true", "1"):
        return True
    if value in ("false", "0"):
        return False
    return None


# ---------------------------------------------------------------------------
# Reading one CONSTANT-SPECIFICATION's value
# ---------------------------------------------------------------------------

_VALUE_SPEC = ar_tag("VALUE-SPEC")
_SW_VALUE_CONT = ar_tag("SW-VALUE-CONT")
_SW_VALUES_PHYS = ar_tag("SW-VALUES-PHYS")
_V = ar_tag("V")
_VALUE = ar_tag("VALUE")
_SHORT_LABEL = ar_tag("SHORT-LABEL")
_FIELDS = ar_tag("FIELDS")


#: Why an empty or whitespace-only leaf is not read -- a number's or a text's.
_NO_VALUE_TEXT = "a value specification carries no value text"


def _read_constant_scalar(text: str | None, *, grammar: NumberGrammar) -> tuple[ConstantScalar | None, str | None]:
    """One leaf value's text -> a number, or a reason it is not one.

    **Exactly, or not at all.** An integer spelling is the ``int`` of any width; a float spelling is the ``float``
    only where that float holds the text exactly, and is otherwise refused with a reason
    (:func:`_inexact_value_reason`), a spelling that underflows to zero included. One that overflows is refused.

    The text is read by its field's *grammar* (:data:`NumberGrammar`): a ``NUMERICAL-VALUE-SPECIFICATION``'s
    ``VALUE`` is a formula, an ``APPLICATION-VALUE-SPECIFICATION``'s ``V`` the pattern. The spellings are matched
    as anchored patterns, never handed to ``int()``/``float()`` directly, which accept spellings ARXML does not use
    (``int("1_000")``, ``float("nan")``) and would turn a reportable skip into an exception mid-import.

    Hexadecimal, octal and binary are read as their value and the radix is dropped: ``0xFF``, ``0377`` and
    ``255`` all arrive as the int 255, so a round trip compares values, never spellings. The raw spelling is kept on
    :attr:`ConstantScalar.radix_source` so the import report can say the normalization happened.

    **What this does not reach:** a value nested deeper than CPython's recursion limit.
    :func:`read_value_specification` descends ARRAY/RECORD members with no depth bound of its own, so an export
    nesting a value specification some thousand levels deep raises ``RecursionError`` instead of skipping with a
    reason; no bound is set, because none was measured. The digit bounds below exist because CPython's digit limit
    is a stated constant; they reach only a value this function is given: a hand-written ``init:`` integer reaches
    ``schema.py`` without passing here, and nothing bounds it there.
    """
    # `written` is the text as written, kept for the radix line; `spelled` is what the grammar reads
    # (`stripped_spelling`: a formula's whitespace after its sign removed).
    written = (text or "").strip(NUMBER_PADDING)
    if not written:
        return None, _NO_VALUE_TEXT
    spelled = stripped_spelling(written, grammar=grammar)
    integer = INTEGER_SPELLING[grammar].fullmatch(spelled)
    if integer is not None:
        sign, digits, base, word = integer_digits(integer)
        if base != 10:
            value = sign * int(digits, base)
            # The radix is dropped, so this value leaves as a decimal YAML scalar and `yaml.safe_dump` would raise
            # there, long after the importer has written files; the question is asked here, where the reason still
            # has a value specification to name.
            if not writable_as_decimal(value):
                return None, (
                    f"value has {len(digits)} {word} digits, whose decimal form is above "
                    f"this interpreter's {sys.get_int_max_str_digits()}-digit limit for writing an integer"
                )
            return ConstantScalar(value=value, radix_source=written), None
        # `int()` of a decimal string above `sys.get_int_max_str_digits()` raises, and an exception here would
        # abort the whole import where one constant is to be skipped with a reason, so the literal is measured
        # before the conversion. The limit is asked for, not hard-coded: an embedder may have raised or disabled
        # it, and a limit of 0 means "no limit", not "no digits".
        limit = sys.get_int_max_str_digits()
        width = len(digits.lstrip("+-"))
        if limit and width > limit:
            return None, (
                f"value has {width} digits, above this interpreter's {limit}-digit limit for reading an integer"
            )
        return ConstantScalar(value=sign * int(digits)), None
    if REAL_SPELLING[grammar].fullmatch(spelled):
        number = float(spelled)
        if not math.isfinite(number):
            return None, f"value '{written}' is not a finite number"
        # The bounds' rule (`parse_exact_number`): a float is the value only where it holds the text --
        # `Decimal(str(number))`, the number the writer prints for it, equals the text's exact decimal. Otherwise
        # (`16777217.000000001`, `0.10000000000000001`, `1e-400`, which underflows to zero) the value is named
        # and not carried, never rounded. `stated_decimal`, never a bare `Decimal(spelled)`: `decimal` raises on
        # an exponent beyond its limits (`1e-99999999999999999999`).
        stated = stated_decimal(spelled)
        if stated is None:
            return None, _unread_exponent_reason(written)
        if Decimal(str(number)) != stated:
            return None, _inexact_value_reason(written, number)
        return ConstantScalar(value=number), None
    return None, f"value '{written}' is not a number this reader can read"


def _inexact_value_reason(raw: str, nearest: float) -> str:
    """Why a finite float spelling is not carried: no IEEE double holds it exactly.

    SWCraft's own limit and not a defect of the export (``Numerical`` is a string with a pattern and states the
    number exactly), so the line is *not supported*, and behavioural because it is an init value.
    """
    return (
        f"value '{raw}' is a number SWCraft cannot hold exactly: it holds an IEEE 754 double, and the "
        f"nearest one is {nearest!r}, so the value is not carried rather than rounded"
    )


def _unread_exponent_reason(raw: str) -> str:
    """Why a float spelling with an exponent ``decimal`` does not construct is not carried.

    Not :func:`_inexact_value_reason`'s sentence, which states a fact this path cannot establish:
    ``0.0e99999999999999999999`` *is* zero, which a double holds exactly. What is true of every such text is that
    SWCraft cannot compare it with the double it would hold, so the value is not carried -- the same line, tag and
    category as the inexact one.
    """
    return (
        f"value '{raw}' has an exponent beyond the range SWCraft compares exactly, so it cannot show that "
        "an IEEE 754 double holds the value, and the value is not carried rather than rounded"
    )


def _with_label_and_form(
    read: tuple[ConstantScalar | None, str | None], node: ET.Element, form: ValueForm
) -> tuple[ConstantScalar | None, str | None]:
    """*read*'s scalar with *node*'s own ``SHORT-LABEL`` and the *form* it was read from.

    The one place a leaf's form is set: every leaf of a value specification passes through here."""
    scalar, reason = read
    if scalar is not None:
        scalar.label = node.findtext(_SHORT_LABEL)
        scalar.form = form
    return scalar, reason


def _read_text_scalar(text: str | None) -> tuple[ConstantScalar | None, str | None]:
    """One text leaf -- a ``VT`` or a text ``VALUE`` -- as written, or a reason.

    Both are ``VERBATIM-STRING``s in the schemas, so the text is kept exactly: it names an entry, and a padded text
    names a different one. A text with nothing but whitespace names none and is refused (:data:`_NO_VALUE_TEXT`).
    """
    if text is None or not text.strip():
        return None, _NO_VALUE_TEXT
    return ConstantScalar(value=text), None


def _read_application_value(node: ET.Element) -> tuple[ConstantScalar | None, str | None]:
    """One ``APPLICATION-VALUE-SPECIFICATION`` -> its single value, or a reason.

    ``CATEGORY``, when present, must be ``VALUE``, the category of a single value (``[constr_1006]``); an absent
    one is read, as both schemas admit it. ``SW-VALUES-PHYS`` must hold **exactly one child, a ``V`` or a ``VT``**:
    none, two, a ``V`` beside a ``VT``, a ``VF``, a ``VTF`` or a ``VG`` is refused with what it holds. The
    ``SW-VALUE-CONT``'s ``UNIT-REF`` is recorded as written.

    **What this does not reach:** ``SW-ARRAYSIZE``, ``SW-AXIS-CONTS`` and ``UNIT-DISPLAY-NAME`` are ignored with no
    line: a size of one is the scalar form, and a compound category -- the only one a larger size or an axis
    belongs to -- is refused by its ``CATEGORY``. An application value that states a larger size under ``VALUE`` or
    no category is read as its one value.
    """
    category = node.findtext(CATEGORY)
    category = None if category is None else category.strip(NUMBER_PADDING)
    if category is not None and category != "VALUE":
        return None, (
            f"APPLICATION-VALUE-SPECIFICATION of CATEGORY '{category}' is not read; only the single "
            "value of CATEGORY VALUE is"
        )
    cont = node.find(_SW_VALUE_CONT)
    phys = cont.find(_SW_VALUES_PHYS) if cont is not None else None
    entries = list(phys) if phys is not None else []
    if len(entries) != 1 or entries[0].tag not in (_V, _VT):
        held = f" ({', '.join(local_tag(entry.tag) for entry in entries)})" if entries else ""
        return None, (
            f"APPLICATION-VALUE-SPECIFICATION carries {len(entries)} SW-VALUES-PHYS entries{held}; "
            "only a single V or VT is read"
        )
    (entry,) = entries
    scalar, reason = _with_label_and_form(
        _read_text_scalar(entry.text) if entry.tag == _VT else _read_constant_scalar(entry.text, grammar="pattern"),
        node,
        ValueForm.APPLICATION,
    )
    if scalar is not None and cont is not None:
        scalar.unit_ref = cont.findtext(_UNIT_REF)
    return scalar, reason


def read_value_specification(node: ET.Element) -> tuple[ConstantValue | None, str | None]:
    """One value-specification node -> a `ConstantValue`, or a reason.

    The value-specification kinds below are read, and no other tag is guessed at: an unread shape returns its own
    tag in the reason so the skip line names what was there. A TEXT-VALUE-SPECIFICATION's ``VALUE`` is read as a
    text, and an APPLICATION-VALUE-SPECIFICATION's one ``V`` or ``VT`` (:func:`_read_application_value`). Each
    leaf records the form it had.

    **What this does not reach:** an APPLICATION-VALUE-SPECIFICATION whose ``SW-VALUES-PHYS`` carries anything but
    exactly one ``V`` or ``VT`` (AUTOSAR allows several, for an array written out flat) is refused with what it
    holds: the multi-value form is unmeasured and reading it would be a guess. A rule-based value, a reference
    value and the other value specifications are refused by their tag.
    """
    tag = local_tag(node.tag)
    if tag == "APPLICATION-VALUE-SPECIFICATION":
        return _read_application_value(node)
    if tag == "NUMERICAL-VALUE-SPECIFICATION":
        value_el = node.find(_VALUE)
        if value_el is None:
            return None, "NUMERICAL-VALUE-SPECIFICATION carries no VALUE"
        return _with_label_and_form(_read_constant_scalar(value_el.text, grammar="formula"), node, ValueForm.NUMERICAL)
    if tag == "TEXT-VALUE-SPECIFICATION":
        value_el = node.find(_VALUE)
        if value_el is None:
            return None, "TEXT-VALUE-SPECIFICATION carries no VALUE"
        return _with_label_and_form(_read_text_scalar(value_el.text), node, ValueForm.TEXT)
    if tag == "ARRAY-VALUE-SPECIFICATION":
        members: list[ConstantValue] = []
        elements_el = node.find(ELEMENTS)
        for child in list(elements_el) if elements_el is not None else []:
            member, reason = read_value_specification(child)
            if member is None:
                return None, reason
            members.append(member)
        return ConstantArray(members=members, label=node.findtext(_SHORT_LABEL)), None
    if tag == "RECORD-VALUE-SPECIFICATION":
        fields: list[ConstantRecordField] = []
        fields_el = node.find(_FIELDS)
        for child in list(fields_el) if fields_el is not None else []:
            member, reason = read_value_specification(child)
            if member is None:
                return None, reason
            fields.append(ConstantRecordField(label=child.findtext(_SHORT_LABEL), value=member))
        return ConstantRecord(fields=fields, label=node.findtext(_SHORT_LABEL)), None
    return None, f"{tag} is not a value specification this reader reads"


def read_constant_specification(entry: RawElement, skip_log: SkipLog) -> ConstantSpecInfo:
    """One CONSTANT-SPECIFICATION -> its value, or the reason it was not read.

    Nothing is skip-logged here: an unread constant only matters where something references it, and that is where
    the reason is reported."""
    del skip_log  # uniform dispatch signature (see _TYPED_ELEMENT_READERS); unused here
    node = entry.node
    name = node.findtext(SHORT_NAME) or ""
    spec_el = node.find(_VALUE_SPEC)
    children = list(spec_el) if spec_el is not None else []
    if len(children) != 1:
        return ConstantSpecInfo(
            path=entry.path,
            name=name,
            value=None,
            unreadable_reason=(
                f"CONSTANT-SPECIFICATION carries {len(children)} VALUE-SPEC children; expected exactly one"
            ),
        )
    value, reason = read_value_specification(children[0])
    return ConstantSpecInfo(path=entry.path, name=name, value=value, unreadable_reason=reason)


def read_init_value_ref(node: ET.Element) -> tuple[str | None, str | None]:
    """`node`'s own INIT-VALUE, as (constant path, reason it was not read).

    Both are None when there is no INIT-VALUE at all, the ordinary case. An INIT-VALUE that is there but is *not* a
    CONSTANT-REFERENCE (a value specification written in place, which this function does not resolve) yields the
    reason instead, so the caller reports it rather than dropping it silently.
    """
    init_el = node.find(INIT_VALUE)
    if init_el is None:
        return None, None
    reference = init_el.find(CONSTANT_REFERENCE)
    if reference is None:
        inner = [local_tag(child.tag) for child in list(init_el)]
        return None, (
            "INIT-VALUE is not a CONSTANT-REFERENCE (it carries " + (", ".join(inner) if inner else "nothing") + ")"
        )
    ref = reference.findtext(_CONSTANT_REF)
    if not ref:
        return None, "INIT-VALUE's CONSTANT-REFERENCE carries no CONSTANT-REF"
    return ref, None
