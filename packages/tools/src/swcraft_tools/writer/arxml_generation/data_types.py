"""The data types: their order, the enum and record checks, and every data-type emitter.

Base, implementation and application types, compu methods, units, constraints, mapping sets and
composites, and the data description elements.

The ``{enum}_CompuMethod`` form is kept because readers depend on it;
``packages/tools/tests/fixtures/arxml_golden/README.md`` lists its consumer. Not written: a ``{base}_impl`` twin
(a base type is its ``SW-BASE-TYPE`` alone, and every implementation type is one the model declares).
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Sequence
from typing import Any

from lxml import etree

from swcraft_tools.data_description import DataDescription
from swcraft_tools.guarantee import required
from swcraft_tools.schema import (
    ApplicationDataType,
    ArrayDataType,
    BaseDataType,
    ConversionLimits,
    DataConstr,
    DataType,
    EnumDataType,
    EnumLiteral,
    ImplementationArrayDataType,
    ImplementationRecordDataType,
    Linear,
    LinearLimits,
    MappingSet,
    PointerDataType,
    RecordDataType,
    ReferenceDataType,
    TableEntry,
    TextTable,
    Unit,
    ValueDataType,
)
from swcraft_tools.validator import (
    composite_map_difference,
    conversion_unit_records,
    data_type_references,
    mapped_pointer,
    xml_unrepresentable_text_message,
)
from swcraft_tools.validator.data_types import (
    COMPOSITE_MAP_REPAIR,
    MAP_MAY_APPLICATION_KINDS,
    MAP_MAY_APPLICATION_REPAIR,
    MAP_MAY_IMPLEMENTATION_KINDS,
    MAP_MAY_IMPLEMENTATION_REPAIR,
)
from swcraft_tools.validator.description_elements import chain_text
from swcraft_tools.writer.arxml_generation.naming import (
    APPLICATION_CATEGORY,
    COMPU_METHOD_SUFFIX,
    COMPU_SUFFIX,
    HOME_PACKAGE,
    RANGE_SUFFIX,
    UNIT_SUFFIX,
    application_member_category,
    application_type_ref_dest,
    check_identifiers,
    generated_data_type_forms,
    placed_path,
    resolve_application_type_ref,
    resolve_type_ref,
    type_ref_dest,
)
from swcraft_tools.writer.arxml_xml import (
    ArxmlDocument,
    ArxmlPackage,
    PackagePlacement,
    named_element,
    reference_element,
    set_description,
    set_uuid,
    sub_element,
)
from swcraft_tools.xml_text import xml_unrepresentable_character


def composite_dependencies(dt: DataType) -> list[str]:
    """Return the names this composite data type directly references.

    The record field types, or the single array element type; empty for every
    other kind. Names of non-composites are returned too: the caller
    (:func:`topological_sort_data_types`) draws no edge for them.
    """
    if isinstance(dt, RecordDataType):
        return [f.type for f in dt.fields]
    if isinstance(dt, ArrayDataType):
        return [dt.element_type]
    return []


def topological_sort_data_types(
    types: Sequence[DataType],
    dependencies_of: Callable[[DataType], list[str]],
    label: str,
) -> list[DataType]:
    """Topologically sort one batch of data types so dependencies precede dependents.

    Ties are broken by input order. A dependency outside *types* draws no edge.

    Args:
        dependencies_of: the names one element depends on.
        label: the kind the cycle refusal names (``"Composite"``, ``"Implementation"``).

    Raises:
        ValueError: if the batch's dependency graph contains a cycle.
    """
    names = {dt.name for dt in types}
    by_name = {dt.name: dt for dt in types}
    # dependency name -> list of dependent names (edges: dependency -> dependent)
    dependents: dict[str, list[str]] = {name: [] for name in names}
    in_degree: dict[str, int] = {name: 0 for name in names}

    for dt in types:
        for dep_name in dependencies_of(dt):
            if dep_name not in names:
                continue
            # A self-reference never reaches zero in-degree, so it is reported
            # as a cycle below.
            dependents[dep_name].append(dt.name)
            in_degree[dt.name] += 1

    # Deterministic queue: process zero-in-degree nodes in original declaration order.
    queue = [dt.name for dt in types if in_degree[dt.name] == 0]
    sorted_names: list[str] = []
    while queue:
        name = queue.pop(0)
        sorted_names.append(name)
        for dependent_name in dependents[name]:
            in_degree[dependent_name] -= 1
            if in_degree[dependent_name] == 0:
                queue.append(dependent_name)

    if len(sorted_names) != len(types):
        remaining = [dt.name for dt in types if dt.name not in sorted_names]
        cycle_desc = " -> ".join(sorted(remaining) + [sorted(remaining)[0]])
        raise ValueError(f"{label} data type dependency cycle: {cycle_desc}")

    return [by_name[name] for name in sorted_names]


def _check_enum_literals(dt: EnumDataType) -> None:
    """Reject an enum whose literals collide by name or by value.

    A literal is a ``SHORT-NAME`` of its own, so it is identifier-checked too;
    this is the writer's only guard over an enum's members. Nothing is written
    before the whole document is built, so refusing at emit time still leaves
    no partial file.

    Raises:
        ValueError: if a literal name is not a legal AUTOSAR ``Identifier``; if
            two literals share a name, or two literals share a value.
    """
    literals = required(dt.literals, "_emit_enum_type checks stated literals alone")
    check_identifiers(
        (("Enum literal name", literal.name) for literal in literals),
        f"enum '{dt.name}'",
    )

    _lit_names = [lit.name for lit in literals]
    _lit_name_dups = {n for n in _lit_names if _lit_names.count(n) > 1}
    if _lit_name_dups:
        raise ValueError(
            f"Enum '{dt.name}' has duplicate literal name(s) {sorted(_lit_name_dups)}; "
            "literal names must be unique within an enum."
        )
    _lit_values = [lit.value for lit in literals]
    _lit_value_dups = {v for v in _lit_values if _lit_values.count(v) > 1}
    if _lit_value_dups:
        raise ValueError(
            f"Enum '{dt.name}' has duplicate literal value(s) {sorted(_lit_value_dups)}; "
            "literal values must be unique within an enum."
        )


def _check_record_fields(dt: RecordDataType) -> None:
    """Reject a record whose fields collide by name.

    A field is an ``APPLICATION-RECORD-ELEMENT`` ``SHORT-NAME``, so it is
    identifier-checked too; this is the only writer guard that sees it.

    Raises:
        ValueError: if a field name is not a legal AUTOSAR ``Identifier``; if two
            fields share the same name.
    """
    check_identifiers(
        (("Record field name", field.name) for field in dt.fields),
        f"record '{dt.name}'",
    )

    _field_names = [f.name for f in dt.fields]
    _field_name_dups = {n for n in _field_names if _field_names.count(n) > 1}
    if _field_name_dups:
        raise ValueError(
            f"Record '{dt.name}' has duplicate field name(s) {sorted(_field_name_dups)}; "
            "field names must be unique within a record."
        )


def _record_field_ref(
    dt: RecordDataType,
    field: Any,
    type_registry: DataDescription,
) -> str:
    """Resolve one record field's type to its path, or raise.

    Called by :func:`_emit_record_type` for the raise alone, before it creates any element; the path is discarded
    because :func:`emit_type_reference` must take path and ``DEST`` from one lookup.

    Raises:
        ValueError: if the field's type is not declared in the ``application_types`` layer (an implementation type's
            name included).
    """
    ref = resolve_application_type_ref(field.type, type_registry)
    if ref is None:
        raise ValueError(
            f"Data type '{field.type}' referenced by record '{dt.name}' field "
            f"'{field.name}' is not declared in data_types/application/"
        )
    return ref


def _array_element_ref(dt: ArrayDataType, type_registry: DataDescription) -> str:
    """Resolve an array's element type to its path, or raise.

    Called for its raise alone, like :func:`_record_field_ref`.

    Raises:
        ValueError: if the element type is not declared in the ``application_types`` layer.
    """
    ref = resolve_application_type_ref(dt.element_type, type_registry)
    if ref is None:
        raise ValueError(
            f"Data type '{dt.element_type}' referenced by array '{dt.name}' element type is not declared in "
            "data_types/application/"
        )
    return ref


def interface_type_ref(type_name: str | None, type_registry: DataDescription, *, application: bool) -> str:
    """Resolve an interface member's declared type to its path, or raise.

    Args:
        application: the member names an application type, asked of that layer; an implementation type otherwise.

    Raises:
        ValueError: if *type_name* is not declared in the layer its field names.
    """
    ref = None if type_name is None else resolve_type_ref(type_name, type_registry, implementation=not application)
    if ref is None:
        layer = "data_types/application/" if application else "data_types/implementation/"
        raise ValueError(f"Data type '{type_name}' not declared in {layer}")
    return ref


# ---------------------------------------------------------------------------
# Data type emitters, reached from ``_build_document()``.
# ---------------------------------------------------------------------------


def check_base_type_native_declarations(data_types: list[DataType]) -> None:
    """Refuse every base type that declares no ``native_declaration``, naming each, before anything is emitted.

    ``NATIVE-DECLARATION`` is never derived: falling back to the type's name would silently change the C name on a
    rename. A blank value is refused like an absent one.

    Raises:
        ValueError: naming every base type with an absent or blank declaration.
    """
    missing = sorted(dt.name for dt in data_types if isinstance(dt, BaseDataType) and not dt.native_declaration.strip())
    if missing:
        raise ValueError(
            f"Base type(s) {missing} in data_types/base/ declare no native_declaration: the C type name a "
            "SW-BASE-TYPE's NATIVE-DECLARATION carries is never derived. Declare one on each "
            "('swcraft check-model' reports the same model)."
        )


def refuse_unrepresentable_text(owner: str, field: str, text: str) -> None:
    """Refuse a free text XML 1.0 cannot carry with ``check-model``'s own sentence, before it is written.

    ``DESC`` and ``LONG-NAME`` texts are refused by ``arxml_xml``'s paragraph builder instead.

    Raises:
        ValueError: ``rule:text.xml-unrepresentable-character: <message>``.
    """
    character = xml_unrepresentable_character(text)
    if character is None:
        return

    raise ValueError(
        f"rule:text.xml-unrepresentable-character: {xml_unrepresentable_text_message(owner, field, character)}"
    )


def emit_sw_base_type(package: ArxmlPackage, dt: BaseDataType) -> etree._Element:
    """Emit a base type's ``SW-BASE-TYPE`` into *package* — the whole of what a base type emits.

    ``NATIVE-DECLARATION`` is emitted exactly as declared and never derived. ``CATEGORY`` is always
    ``FIXED_LENGTH``: the model has no field for a base type's own category.

    Raises:
        ValueError: if *dt* declares no native declaration, or a blank one.
    """
    if not dt.native_declaration.strip():
        raise ValueError(f"SW-BASE-TYPE {dt.name!r} has no declared NATIVE-DECLARATION, and one is never derived")
    refuse_unrepresentable_text(f"Base type '{dt.name}'", "native_declaration", dt.native_declaration)
    refuse_unrepresentable_text(f"Base type '{dt.name}'", "encoding", dt.encoding)
    node = package.create_element("SW-BASE-TYPE", dt.name, dt.uuid)
    set_description(node, dt.description)
    sub_element(node, "CATEGORY", "FIXED_LENGTH")
    sub_element(node, "BASE-TYPE-SIZE", dt.size)
    sub_element(node, "BASE-TYPE-ENCODING", dt.encoding)
    sub_element(node, "NATIVE-DECLARATION", dt.native_declaration)
    return node


def _emit_implementation_data_type(
    package: ArxmlPackage,
    name: str,
    base_type_name: str,
    *,
    data_constr: str | None = None,
    compu_method: str | None = None,
) -> etree._Element:
    """Emit an ``IMPLEMENTATION-DATA-TYPE`` of category ``VALUE`` named *name* over *base_type_name*.

    The shape a ``value_type`` emits: exactly one ``BASE-TYPE-REF``, to the
    ``SW-BASE-TYPE`` of its declared base (``[constr_1009]`` gives ``baseType``
    multiplicity ``1`` under ``VALUE``), and ``SW-CALIBRATION-ACCESS``. A
    *compu_method* (the ``texttable`` a value type's ``compu_method_ref`` names)
    adds a ``COMPU-METHOD-REF`` and a *data_constr* a ``DATA-CONSTR-REF``, in
    the order ``group SW-DATA-DEF-PROPS-CONTENT`` (XSD 4.2.2 ``:59278``, 4.3.0
    ``:68514``) gives as one ``xsd:sequence``: ``BASE-TYPE-REF``
    (``:59321`` / ``:68557``), ``SW-CALIBRATION-ACCESS`` (``:59340`` / ``:68576``),
    ``COMPU-METHOD-REF`` (``:59375`` / ``:68611``) and ``DATA-CONSTR-REF``
    (``:59388`` / ``:68624``), the same at both versions.

    Args:
        name: the element's ``SHORT-NAME``.
        base_type_name: the declared base type whose ``SW-BASE-TYPE`` is referenced.
        data_constr: the ``SHORT-NAME`` of the type's own ``DATA-CONSTR``, or ``None``.
        compu_method: the name of the ``compu_methods`` element the type names, or ``None``.
    """
    node = package.create_element("IMPLEMENTATION-DATA-TYPE", name)
    sub_element(node, "CATEGORY", "VALUE")
    props = sub_element(node, "SW-DATA-DEF-PROPS")
    variants = sub_element(props, "SW-DATA-DEF-PROPS-VARIANTS")
    conditional = sub_element(variants, "SW-DATA-DEF-PROPS-CONDITIONAL")
    reference_element(
        conditional,
        "BASE-TYPE-REF",
        placed_path(HOME_PACKAGE.BASE_TYPES, base_type_name),
        dest="SW-BASE-TYPE",
    )
    sub_element(conditional, "SW-CALIBRATION-ACCESS", "NOT-ACCESSIBLE")
    if compu_method is not None:
        reference_element(
            conditional, "COMPU-METHOD-REF", placed_path(HOME_PACKAGE.COMPU_METHODS, compu_method), dest="COMPU-METHOD"
        )
    if data_constr is not None:
        reference_element(
            conditional,
            "DATA-CONSTR-REF",
            placed_path(HOME_PACKAGE.IMPLEMENTATION_TYPES, data_constr),
            dest="DATA-CONSTR",
        )
    return node


def emit_value_type(
    package: ArxmlPackage,
    dt: ValueDataType,
    type_registry: DataDescription,
) -> etree._Element:
    """Emit a value type as an ``IMPLEMENTATION-DATA-TYPE`` of category ``VALUE`` over its base type.

    The base and the description are validated before anything is emitted. A declared ``value_min`` or ``value_max``
    is written as the type's own ``{name}_Range`` ``DATA-CONSTR`` of ``INTERNAL-CONSTRS``, emitted just before the
    type and referenced by a ``DATA-CONSTR-REF`` after ``SW-CALIBRATION-ACCESS``, the place
    ``SW-DATA-DEF-PROPS-CONTENT``'s sequence gives it (XSD 4.2.2 and 4.3.0 alike). Table 5.18 admits ``dataConstr``
    ``0..1`` under ``VALUE``, made binding by ``[constr_1009]``; ``INTERNAL-CONSTRS`` and not ``PHYS-CONSTRS``,
    because ``[TPS_SWCT_01288]`` has internal constraints interpreted only with respect to implementation data
    types.

    ``unit`` has no place: Table 5.18's ``unit`` row is empty for every category, so it is not emitted. A
    ``compu_method_ref`` is written as a ``COMPU-METHOD-REF`` to the ``texttable`` it names.

    Raises:
        ValueError: if the base is not declared in the ``base_types`` layer — the writer's half of
            ``rule:data-type.value-type-undeclared-base``.
    """
    base = type_registry.base(dt.base)
    if base is None:
        raise ValueError(f"Value type '{dt.name}' base type '{dt.base}' is not declared in data_types/base/.")
    # Before the first element: `set_description` below would refuse the same
    # text only after the constraint and the type are in the package.
    refuse_unrepresentable_text(f"Data type '{dt.name}'", "description", dt.description)
    ranged = RANGE_SUFFIX in generated_data_type_forms(dt)
    if ranged:
        _emit_data_constr(package, f"{dt.name}{RANGE_SUFFIX}", "INTERNAL-CONSTRS", dt.value_min, dt.value_max)
    node = _emit_implementation_data_type(
        package,
        dt.name,
        dt.base,
        data_constr=f"{dt.name}{RANGE_SUFFIX}" if ranged else None,
        compu_method=dt.compu_method_ref,
    )
    set_uuid(node, dt.uuid)
    set_description(node, dt.description)
    return node


def _emit_implementation_type_reference(
    parent: etree._Element,
    name: str,
    type_registry: DataDescription,
    *,
    compu_method: str | None = None,
) -> etree._Element:
    """Append ``SW-DATA-DEF-PROPS`` carrying one ``IMPLEMENTATION-DATA-TYPE-REF`` to *name*.

    The path and ``DEST`` are :func:`resolve_type_ref`'s and :func:`type_ref_dest`'s, so an external type stub is
    written as its own ``external_ref`` and ``external_dest``, verbatim. A *compu_method* is written as a
    ``COMPU-METHOD-REF`` before the target: ``group SW-DATA-DEF-PROPS-CONTENT`` orders ``COMPU-METHOD-REF`` (XSD
    4.2.2 ``:59375``, 4.3.0 ``:68611``) before ``IMPLEMENTATION-DATA-TYPE-REF`` (``:59413`` / ``:68649``) at both
    versions.

    Returns:
        The created ``SW-DATA-DEF-PROPS`` element.
    """
    props = sub_element(parent, "SW-DATA-DEF-PROPS")
    variants = sub_element(props, "SW-DATA-DEF-PROPS-VARIANTS")
    conditional = sub_element(variants, "SW-DATA-DEF-PROPS-CONDITIONAL")
    if compu_method is not None:
        reference_element(
            conditional, "COMPU-METHOD-REF", placed_path(HOME_PACKAGE.COMPU_METHODS, compu_method), dest="COMPU-METHOD"
        )
    reference_element(
        conditional,
        "IMPLEMENTATION-DATA-TYPE-REF",
        resolve_type_ref(name, type_registry, implementation=True),
        dest=type_ref_dest(name, type_registry, implementation=True),
    )
    return props


def _emit_reference_type(
    package: ArxmlPackage,
    dt: ReferenceDataType,
    type_registry: DataDescription,
) -> etree._Element:
    """Emit a reference type as an ``IMPLEMENTATION-DATA-TYPE`` of category ``TYPE_REFERENCE``.

    Exactly one ``IMPLEMENTATION-DATA-TYPE-REF``, to the implementation type the model declares as its ``base``
    (``[constr_1009]`` gives ``implementationDataType`` multiplicity ``1`` under ``TYPE_REFERENCE``), and no
    ``BASE-TYPE-REF``; a ``compu_method_ref`` adds one ``COMPU-METHOD-REF`` before the reference.
    """
    node = package.create_element("IMPLEMENTATION-DATA-TYPE", dt.name, dt.uuid)
    set_description(node, dt.description)
    sub_element(node, "CATEGORY", "TYPE_REFERENCE")
    _emit_implementation_type_reference(node, dt.base, type_registry, compu_method=dt.compu_method_ref)
    return node


def _emit_implementation_record(
    package: ArxmlPackage,
    dt: ImplementationRecordDataType,
    type_registry: DataDescription,
) -> etree._Element:
    """Emit an implementation record as an ``IMPLEMENTATION-DATA-TYPE`` of category ``STRUCTURE``.

    One ``IMPLEMENTATION-DATA-TYPE-ELEMENT`` per declared element, in order,
    under ``SUB-ELEMENTS``: ``SHORT-NAME``, ``CATEGORY`` ``TYPE_REFERENCE`` and
    the reference to its type, all at depth one. The type itself carries no
    ``SW-DATA-DEF-PROPS``: the model declares nothing for it to hold.
    :func:`emit_implementation_types` has validated every element first.
    """
    node = package.create_element("IMPLEMENTATION-DATA-TYPE", dt.name, dt.uuid)
    set_description(node, dt.description)
    sub_element(node, "CATEGORY", "STRUCTURE")
    members = sub_element(node, "SUB-ELEMENTS")
    for implementation_element in dt.elements:
        member = named_element(
            members, "IMPLEMENTATION-DATA-TYPE-ELEMENT", implementation_element.name, implementation_element.uuid
        )
        set_description(member, implementation_element.description)
        sub_element(member, "CATEGORY", "TYPE_REFERENCE")
        _emit_implementation_type_reference(member, implementation_element.type, type_registry)
    return node


def _emit_implementation_array(
    package: ArxmlPackage,
    dt: ImplementationArrayDataType,
    type_registry: DataDescription,
) -> etree._Element:
    """Emit an implementation array as an ``IMPLEMENTATION-DATA-TYPE`` of category ``ARRAY``.

    Exactly one sub-element, named ``element_name`` (required by the model, never
    invented), of category ``TYPE_REFERENCE``, carrying ``ARRAY-SIZE`` and
    ``ARRAY-SIZE-SEMANTICS`` ``FIXED-SIZE`` on the sub-element, before its
    ``SW-DATA-DEF-PROPS``: the one place the schema gives them. No
    ``ARRAY-SIZE-HANDLING``: the model declares fixed-size arrays only.
    """
    node = package.create_element("IMPLEMENTATION-DATA-TYPE", dt.name, dt.uuid)
    set_description(node, dt.description)
    sub_element(node, "CATEGORY", "ARRAY")
    member = named_element(sub_element(node, "SUB-ELEMENTS"), "IMPLEMENTATION-DATA-TYPE-ELEMENT", dt.element_name)
    sub_element(member, "CATEGORY", "TYPE_REFERENCE")
    sub_element(member, "ARRAY-SIZE", dt.length)
    sub_element(member, "ARRAY-SIZE-SEMANTICS", "FIXED-SIZE")
    _emit_implementation_type_reference(member, dt.element_type, type_registry)
    return node


def _emit_pointer(
    package: ArxmlPackage,
    dt: PointerDataType,
    type_registry: DataDescription,
) -> etree._Element:
    """Emit a pointer as an ``IMPLEMENTATION-DATA-TYPE`` of category ``DATA_REFERENCE``.

    ``SW-POINTER-TARGET-PROPS`` in the type's one conditional, holding
    ``TARGET-CATEGORY`` ``TYPE_REFERENCE`` (which ``[constr_1177]`` admits) and
    the target's own ``SW-DATA-DEF-PROPS`` with the one reference. A pointer to
    a pointer names another declared pointer, never an inline pointer-to-pointer
    (``[constr_1254]``'s option 1).
    """
    node = package.create_element("IMPLEMENTATION-DATA-TYPE", dt.name, dt.uuid)
    set_description(node, dt.description)
    sub_element(node, "CATEGORY", "DATA_REFERENCE")
    props = sub_element(node, "SW-DATA-DEF-PROPS")
    conditional = sub_element(sub_element(props, "SW-DATA-DEF-PROPS-VARIANTS"), "SW-DATA-DEF-PROPS-CONDITIONAL")
    target = sub_element(conditional, "SW-POINTER-TARGET-PROPS")
    sub_element(target, "TARGET-CATEGORY", "TYPE_REFERENCE")
    _emit_implementation_type_reference(target, dt.target, type_registry)
    return node


#: The kinds the one dependency-ordered implementation pass emits, each with its
#: emitter: these four can depend on each other.
IMPLEMENTATION_PASS_EMITTERS: dict[type, Callable[[ArxmlPackage, Any, DataDescription], etree._Element]] = {
    ReferenceDataType: _emit_reference_type,
    ImplementationRecordDataType: _emit_implementation_record,
    ImplementationArrayDataType: _emit_implementation_array,
    PointerDataType: _emit_pointer,
}


def _implementation_role_refusal(subject: str, name: str, type_registry: DataDescription) -> str | None:
    """Return the writer's sentence for an implementation role naming nothing, or ``None``.

    The role of an implementation record's element, an implementation array's
    element and a pointer's target (``rule:data-type.*-undeclared-*``). The
    ``implementation_types`` layer holds implementation kinds alone, so a
    resolved name is always of an admitted kind.
    """
    if type_registry.implementation(name) is None:
        return f"{subject} '{name}' is not declared in data_types/implementation/."
    return None


def _check_implementation_pass(batch: list[DataType], type_registry: DataDescription) -> None:
    """Refuse every member of the implementation pass whose names or references ``check-model`` reports.

    Run over the whole batch before its first element is created, so a refusal
    leaves no output; in reader order, each kind's checks in the validator's
    order: a reference type's base; an implementation record's element names
    (identifier, then duplicate), then each element's type; an implementation
    array's ``element_name``, then its element type; a pointer's target. Raises
    on the first offender.

    Raises:
        ValueError: naming the offender and the rule's repair.
    """
    for dt in batch:
        refusal: str | None = None
        if isinstance(dt, ReferenceDataType):
            # Every kind the `implementation_types` layer holds is one a reference
            # type's base may name, so a resolved base needs no kind test.
            if type_registry.implementation(dt.base) is None:
                refusal = f"Reference type '{dt.name}' base '{dt.base}' is not declared in data_types/implementation/."
        elif isinstance(dt, ImplementationRecordDataType):
            check_identifiers(
                (("Implementation record element name", element.name) for element in dt.elements),
                f"implementation record '{dt.name}'",
            )
            names = [element.name for element in dt.elements]
            duplicates = sorted({name for name in names if names.count(name) > 1})
            if duplicates:
                refusal = (
                    f"Implementation record '{dt.name}' has duplicate element name(s) {duplicates}; element names "
                    "must be unique within an implementation record."
                )
            for element in dt.elements:
                refusal = refusal or _implementation_role_refusal(
                    f"Implementation record '{dt.name}' element '{element.name}' type", element.type, type_registry
                )
        elif isinstance(dt, ImplementationArrayDataType):
            check_identifiers(
                (("Implementation array element_name", dt.element_name),), f"implementation array '{dt.name}'"
            )
            refusal = _implementation_role_refusal(
                f"Implementation array '{dt.name}' element_type", dt.element_type, type_registry
            )
        elif isinstance(dt, PointerDataType):
            refusal = _implementation_role_refusal(f"Pointer '{dt.name}' target", dt.target, type_registry)
        if refusal is not None:
            raise ValueError(refusal)


def emit_implementation_types(
    package: ArxmlPackage,
    data_types: list[DataType],
    type_registry: DataDescription,
) -> list[etree._Element]:
    """Emit the implementation reference, record, array and pointer types in **one** dependency order.

    The four kinds depend on each other, so they are one batch sorted by :func:`topological_sort_data_types`, ties
    broken by reader order; every name and reference is validated first.

    Returns:
        Every emitted element, dependencies first.

    Raises:
        ValueError: if a reference type's base, a record element's type, an array's element type or a pointer's
            target is undeclared in the ``implementation_types`` layer (an external type stub is admitted in every
            role); on a duplicate element name or a name that is not a legal AUTOSAR ``Identifier``; or on a cycle
            (``rule:data-type.cycle``).
    """
    batch = [dt for dt in data_types if type(dt) in IMPLEMENTATION_PASS_EMITTERS]
    _check_implementation_pass(batch, type_registry)
    # An edge only where a reference names another member of the batch: a value
    # type is emitted by the pass before, and a stub by no pass.

    ordered = topological_sort_data_types(batch, data_type_references, "Implementation")
    return [IMPLEMENTATION_PASS_EMITTERS[type(dt)](package, dt, type_registry) for dt in ordered]


def emit_type_reference(
    parent: etree._Element,
    tag: str,
    name: str,
    type_registry: DataDescription,
    *,
    application: bool = False,
) -> etree._Element:
    """Append a ``TYPE-TREF``-shaped reference to a declared data type.

    Path and ``DEST`` come from the same registry entry. The caller validates *name* first.

    Args:
        application: *name* names an application type; otherwise an implementation type.
    """
    if application:
        dest = application_type_ref_dest(name, type_registry)
        path = resolve_application_type_ref(name, type_registry)
    else:
        dest = type_ref_dest(name, type_registry, implementation=True)
        path = resolve_type_ref(name, type_registry, implementation=True)
    if dest is None:
        raise ValueError(f"Data type '{name}' is not declared")
    return reference_element(parent, tag, path, dest=dest)


def _emit_compu_method(package: ArxmlPackage, dt: EnumDataType) -> etree._Element:
    """Emit an enum's ``{name}_CompuMethod`` ``COMPU-METHOD`` into *package*.

    ``arxml_import/type_mapping.py``'s enum reduction keys on this exact name. Each literal is one closed
    single-point ``COMPU-SCALE`` whose ``DESC`` is the literal's ``description``; the method holds no description of
    its own.
    """
    return _emit_text_table(package, f"{dt.name}{COMPU_METHOD_SUFFIX}", dt.literals or ())


def _emit_text_table(package: ArxmlPackage, name: str, members: Iterable[EnumLiteral | TableEntry]) -> etree._Element:
    """Emit a ``TEXTTABLE`` ``COMPU-METHOD`` named *name*: one closed single-point scale per member.

    The one shape both an enumeration's ``{name}_CompuMethod``
    (:func:`_emit_compu_method`) and a declared ``texttable`` element
    (:func:`_emit_texttable_element`) are written in: ``CATEGORY``,
    ``COMPU-INTERNAL-TO-PHYS`` alone, and per member a ``COMPU-SCALE`` whose
    ``SHORT-LABEL`` and ``COMPU-CONST/VT`` are its name, whose ``DESC`` is its
    ``description`` and whose two closed limits are its value. The method's own
    ``DESC`` is its caller's: a declared element sets it afterwards, at the
    ``Identifiable`` position before ``CATEGORY``; the enum's form has none. So is its ``UUID``: a declared
    element sets it, and the generated form carries none.
    """
    node = package.create_element("COMPU-METHOD", name)
    sub_element(node, "CATEGORY", "TEXTTABLE")
    scales = sub_element(sub_element(node, "COMPU-INTERNAL-TO-PHYS"), "COMPU-SCALES")
    for member in members:
        scale = sub_element(scales, "COMPU-SCALE")
        sub_element(scale, "SHORT-LABEL", member.name)
        set_description(scale, member.description)
        sub_element(scale, "LOWER-LIMIT", member.value).set("INTERVAL-TYPE", "CLOSED")
        sub_element(scale, "UPPER-LIMIT", member.value).set("INTERVAL-TYPE", "CLOSED")
        sub_element(sub_element(scale, "COMPU-CONST"), "VT", member.name)
    return node


def _emit_enum_type(package: ArxmlPackage, dt: EnumDataType) -> tuple[etree._Element, ...]:
    """Emit an enum as its ``TEXTTABLE`` ``COMPU-METHOD`` plus a ``VALUE`` application primitive.

    The compu method precedes the type that references it; the literals and every text are validated before anything
    is emitted. An enumeration naming a texttable states no ``literals``: it generates no ``{name}_CompuMethod``,
    and its ``COMPU-METHOD-REF`` names the declared ``texttable`` element.

    ``TEXTTABLE`` is the method's category and never the type's: the table of categories an application data type
    may take (``[constr_1007]``, table 5.8 at R4.2.2 and R4.3.0) does not list it, and ``[constr_1634]`` (R22-11)
    pairs a ``TEXTTABLE`` method with ``VALUE``. Neither licensed schema constrains the value, so no XSD run checks
    it.

    Returns:
        The ``(COMPU-METHOD, APPLICATION-PRIMITIVE-DATA-TYPE)`` pair, or the type alone for an enumeration naming a
        texttable.

    Raises:
        ValueError: if two literals share a name, two literals share a value, or a ``description`` holds a character
            XML 1.0 cannot carry.
    """
    refuse_unrepresentable_text(f"Data type '{dt.name}'", "description", dt.description)
    if dt.literals is None:
        method_path = placed_path(
            HOME_PACKAGE.COMPU_METHODS,
            required(dt.compu_method_ref, "literal_forms_must_be_exactly_one admits one form"),
        )
        emitted: tuple[etree._Element, ...] = ()
    else:
        _check_enum_literals(dt)
        for literal in dt.literals:
            refuse_unrepresentable_text(
                f"Enum '{dt.name}' literal '{literal.name}'", "description", literal.description
            )
        method_path = placed_path(HOME_PACKAGE.APPLICATION_TYPES, f"{dt.name}{COMPU_METHOD_SUFFIX}")
        emitted = (_emit_compu_method(package, dt),)
    node = package.create_element("APPLICATION-PRIMITIVE-DATA-TYPE", dt.name, dt.uuid)
    set_description(node, dt.description)
    sub_element(node, "CATEGORY", APPLICATION_CATEGORY[EnumDataType])
    props = sub_element(node, "SW-DATA-DEF-PROPS")
    variants = sub_element(props, "SW-DATA-DEF-PROPS-VARIANTS")
    conditional = sub_element(variants, "SW-DATA-DEF-PROPS-CONDITIONAL")
    reference_element(conditional, "COMPU-METHOD-REF", method_path, dest="COMPU-METHOD")
    return (*emitted, node)


def _emit_record_type(
    package: ArxmlPackage,
    dt: RecordDataType,
    type_registry: DataDescription,
) -> etree._Element:
    """Emit a record as an ``APPLICATION-RECORD-DATA-TYPE``.

    Every field's type is resolved before the first element is created, so a
    record with one dangling field type leaves nothing behind in *package*.
    Unlike the array and enum types, a record carries no ``SW-DATA-DEF-PROPS``.

    Raises:
        ValueError: if two fields share a name, or a field's type is not declared.
    """
    _check_record_fields(dt)
    for field in dt.fields:
        _record_field_ref(dt, field, type_registry)
    node = package.create_element("APPLICATION-RECORD-DATA-TYPE", dt.name, dt.uuid)
    set_description(node, dt.description)
    sub_element(node, "CATEGORY", APPLICATION_CATEGORY[RecordDataType])
    elements = sub_element(node, "ELEMENTS")
    for field in dt.fields:
        element = named_element(elements, "APPLICATION-RECORD-ELEMENT", field.name, field.uuid)
        set_description(element, field.description)
        sub_element(element, "CATEGORY", application_member_category(field.type, type_registry))
        emit_type_reference(element, "TYPE-TREF", field.type, type_registry, application=True)
    return node


def _emit_array_type(
    package: ArxmlPackage,
    dt: ArrayDataType,
    type_registry: DataDescription,
) -> etree._Element:
    """Emit an array as an ``APPLICATION-ARRAY-DATA-TYPE``.

    The single ``ELEMENT`` is always named ``Element``, and the type carries an
    empty ``SW-DATA-DEF-PROPS-VARIANTS``; both are kept because the goldens
    contain them.

    Raises:
        ValueError: if the element type is not declared.
    """
    _array_element_ref(dt, type_registry)
    node = package.create_element("APPLICATION-ARRAY-DATA-TYPE", dt.name, dt.uuid)
    set_description(node, dt.description)
    sub_element(node, "CATEGORY", APPLICATION_CATEGORY[ArrayDataType])
    sub_element(sub_element(node, "SW-DATA-DEF-PROPS"), "SW-DATA-DEF-PROPS-VARIANTS")
    element = named_element(node, "ELEMENT", "Element")
    sub_element(element, "CATEGORY", application_member_category(dt.element_type, type_registry))
    emit_type_reference(element, "TYPE-TREF", dt.element_type, type_registry, application=True)
    sub_element(element, "ARRAY-SIZE-SEMANTICS", "FIXED-SIZE")
    sub_element(element, "MAX-NUMBER-OF-ELEMENTS", dt.length)
    return node


def _emit_unit(package: ArxmlPackage, dt: ApplicationDataType) -> etree._Element:
    """Emit an application type's ``{name}_Unit`` ``UNIT`` into *package*.

    The free-text ``unit`` goes into ``DISPLAY-NAME`` exactly as held; ``FACTOR-SI-TO-UNIT``, ``OFFSET-SI-TO-UNIT``
    and ``PHYSICAL-DIMENSION-REF`` are not written. What this does not reach: the compatibility rule compares units
    stripped, so ``"m"`` and ``" m "`` are one unit to it and two display names in the file.
    """
    refuse_unrepresentable_text(f"Application type '{dt.name}'", "unit", dt.unit)
    node = package.create_element("UNIT", f"{dt.name}{UNIT_SUFFIX}")
    sub_element(node, "DISPLAY-NAME", dt.unit)
    return node


def _emit_application_compu_method(package: ArxmlPackage, dt: ApplicationDataType) -> etree._Element:
    """Emit an application type's ``{name}_Compu`` ``COMPU-METHOD`` into *package*.

    The numerator is ``[offset, factor]`` and the denominator ``[1]``, lowest power first (:func:`_emit_linear`); a
    swapped order is still XSD-valid, so no schema check reaches it.

    The scale carries the conversion's own ``limits`` only: ``[TPS_SWCT_01548]`` (SWCT R4.2.2 ``:16830-16833``,
    R4.3.0 ``:18289-18292``) reads a scale's limits as the limiting values *before* the conversion is applied, not a
    copy of the type's physical ``range`` (the ``DATA-CONSTR``'s).

    ``UNIT-REF`` is second in ``group COMPU-METHOD``, after ``DISPLAY-FORMAT`` and before ``COMPU-INTERNAL-TO-PHYS``
    (XSD 4.2.2 ``:12834``, 4.3.0 ``:14300``). ``[constr_1175]`` (SWCT R4.2.2 ``:16954``, R4.3.0 ``:18398``): a compu
    method *"shall refer to a unit unless the CompuMethod's category is one of TEXTTABLE, BITFIELD_TEXTTABLE, or
    IDENTICAL"*, and every declared conversion (``conversion: {}`` included) is ``LINEAR``.

    Raises:
        ValueError: if *dt* states no unit by either form (a blank ``unit`` is none).
    """
    unit_path = stated_form_path(dt, generated_data_type_forms(dt), UNIT_SUFFIX, HOME_PACKAGE.UNITS, dt.unit_ref)
    if unit_path is None:
        raise ValueError(
            "rule:data-type.conversion-without-unit: "
            + "; ".join(record.message for record in conversion_unit_records(DataDescription([dt])))
        )
    conversion = required(dt.conversion, "generated_data_type_forms emits a stated conversion alone")
    return _emit_linear(
        package, f"{dt.name}{COMPU_SUFFIX}", unit_path, conversion.factor, conversion.offset, conversion.limits
    )


def _emit_linear(
    package: ArxmlPackage,
    name: str,
    unit_path: str,
    factor: int | float,
    offset: int | float,
    limits: LinearLimits | ConversionLimits | None,
) -> etree._Element:
    """Emit a ``LINEAR`` ``COMPU-METHOD`` named *name*: ``UNIT-REF`` and one scale ``[offset, factor] / [1]``.

    The one shape an application type's ``{name}_Compu`` and a declared ``linear`` element are written in; no scale
    label, and the method's ``DESC`` is its caller's. Each declared bound of *limits* is written exactly as the
    scale's ``LOWER-LIMIT`` / ``UPPER-LIMIT`` with its ``INTERVAL-TYPE``: ``group COMPU-SCALE`` orders the limits
    after ``SHORT-LABEL``, ``SYMBOL``, ``DESC`` and ``MASK`` and before the scale's contents (XSD 4.2.2 ``:12990``,
    ``:12996``; 4.3.0 ``:14456``, ``:14462``). An absent bound is not written. A declared element sets its ``UUID``;
    the generated form carries none.
    """
    node = package.create_element("COMPU-METHOD", name)
    sub_element(node, "CATEGORY", "LINEAR")
    reference_element(node, "UNIT-REF", unit_path, dest="UNIT")
    scales = sub_element(sub_element(node, "COMPU-INTERNAL-TO-PHYS"), "COMPU-SCALES")
    scale = sub_element(scales, "COMPU-SCALE")
    if limits is not None:
        for tag, bound in (("LOWER-LIMIT", limits.lower), ("UPPER-LIMIT", limits.upper)):
            if bound is not None:
                sub_element(scale, tag, bound.value).set("INTERVAL-TYPE", bound.interval.upper())
    coeffs = sub_element(scale, "COMPU-RATIONAL-COEFFS")
    numerator = sub_element(coeffs, "COMPU-NUMERATOR")
    # Lowest power first: the constant term, then the coefficient of `internal`.
    sub_element(numerator, "V", offset)
    sub_element(numerator, "V", factor)
    sub_element(sub_element(coeffs, "COMPU-DENOMINATOR"), "V", 1)
    return node


def _emit_data_constr(
    package: ArxmlPackage,
    name: str,
    constrs_tag: str,
    lower: int | float | None,
    upper: int | float | None,
    *,
    level: int | None = None,
) -> etree._Element:
    """Emit a ``{name}_Range`` ``DATA-CONSTR`` into *package*: one rule, one *constrs_tag*.

    * ``PHYS-CONSTRS`` for an application type's ``range``: its bounds are physical;
    * ``INTERNAL-CONSTRS`` for a value type's ``value_min`` / ``value_max``: ``[TPS_SWCT_01288]`` interprets
      internal constraints only with respect to implementation data types, and physical ones only with respect to
      application data types.

    Each bound is emitted only when declared, written exactly, with ``INTERVAL-TYPE="CLOSED"``. ``CONSTR-LEVEL`` is
    written only for a declared ``data_constr`` element's *level*, first in the rule: ``group DATA-CONSTR-RULE``
    orders ``CONSTR-LEVEL`` (XSD 4.2.2 ``:14693``, 4.3.0 ``:16382``) before ``PHYS-CONSTRS`` (``:14703`` /
    ``:16392``). A ``range: {}`` emits a constraint that constrains nothing, on purpose: ``range``'s presence is the
    declaration. A declared element sets its ``UUID``; a generated ``{name}_Range`` carries none.
    """
    node = package.create_element("DATA-CONSTR", name)
    rule = sub_element(sub_element(node, "DATA-CONSTR-RULES"), "DATA-CONSTR-RULE")
    if level is not None:
        sub_element(rule, "CONSTR-LEVEL", level)
    constrs = sub_element(rule, constrs_tag)
    if lower is not None:
        sub_element(constrs, "LOWER-LIMIT", lower).set("INTERVAL-TYPE", "CLOSED")
    if upper is not None:
        sub_element(constrs, "UPPER-LIMIT", upper).set("INTERVAL-TYPE", "CLOSED")
    return node


def stated_form_path(
    dt: ApplicationDataType, forms: Collection[str], suffix: str, home: PackagePlacement.Home, ref: str | None
) -> str | None:
    """Return the path an application type's reference to one of its three properties names, or ``None``.

    The type's own private form ``{name}{suffix}`` where it states the property
    inline (*suffix* among its generated *forms*), the declared element *ref* names
    in *home* where it names one, else none. One decision, so the type's
    ``UNIT-REF`` and its ``{name}_Compu``'s cannot disagree.
    """
    if suffix in forms:
        return placed_path(HOME_PACKAGE.APPLICATION_TYPES, f"{dt.name}{suffix}")
    return placed_path(home, ref) if ref is not None else None


def emit_application_type(package: ArxmlPackage, dt: ApplicationDataType) -> etree._Element:
    """Emit one declared ``application_type`` and the elements its fields derive.

    An ``APPLICATION-PRIMITIVE-DATA-TYPE`` of category ``VALUE``, preceded by the ``UNIT``, ``COMPU-METHOD`` and
    ``DATA-CONSTR`` it references, each emitted only when its field is declared inline
    (:func:`generated_data_type_forms`); a property stated by reference (``unit_ref``, ``compu_method_ref``,
    ``data_constr_ref``) writes its reference to the named element instead. A type that declares none carries no
    ``SW-DATA-DEF-PROPS``.

    Inside ``SW-DATA-DEF-PROPS-CONDITIONAL`` the references are written ``COMPU-METHOD-REF``, ``DATA-CONSTR-REF``,
    ``UNIT-REF``, the order ``group SW-DATA-DEF-PROPS-CONTENT`` gives at 4.2.2 and 4.3.0 alike.

    Returns:
        The created ``APPLICATION-PRIMITIVE-DATA-TYPE``; the derived elements are siblings already appended before
        it.

    Raises:
        ValueError: if the ``description`` or the ``unit`` holds a character XML 1.0 cannot carry, judged before the
            first element.
    """
    refuse_unrepresentable_text(f"Data type '{dt.name}'", "description", dt.description)
    refuse_unrepresentable_text(f"Application type '{dt.name}'", "unit", dt.unit)
    forms = generated_data_type_forms(dt)
    if UNIT_SUFFIX in forms:
        _emit_unit(package, dt)
    if COMPU_SUFFIX in forms:
        _emit_application_compu_method(package, dt)
    if RANGE_SUFFIX in forms:
        value_range = required(dt.range, "generated_data_type_forms emits a stated range alone")
        _emit_data_constr(package, f"{dt.name}{RANGE_SUFFIX}", "PHYS-CONSTRS", value_range.min, value_range.max)

    node = package.create_element("APPLICATION-PRIMITIVE-DATA-TYPE", dt.name, dt.uuid)
    set_description(node, dt.description)
    sub_element(node, "CATEGORY", APPLICATION_CATEGORY[ApplicationDataType])
    # Each property's reference, in the schema's order: the private form where the
    # type states it inline, the declared element where it names one, else none.
    references = [
        (tag, dest, path)
        for tag, dest, path in (
            (
                "COMPU-METHOD-REF",
                "COMPU-METHOD",
                stated_form_path(dt, forms, COMPU_SUFFIX, HOME_PACKAGE.COMPU_METHODS, dt.compu_method_ref),
            ),
            (
                "DATA-CONSTR-REF",
                "DATA-CONSTR",
                stated_form_path(dt, forms, RANGE_SUFFIX, HOME_PACKAGE.DATA_CONSTRAINTS, dt.data_constr_ref),
            ),
            ("UNIT-REF", "UNIT", stated_form_path(dt, forms, UNIT_SUFFIX, HOME_PACKAGE.UNITS, dt.unit_ref)),
        )
        if path is not None
    ]
    if not references:
        return node
    conditional = sub_element(
        sub_element(sub_element(node, "SW-DATA-DEF-PROPS"), "SW-DATA-DEF-PROPS-VARIANTS"),
        "SW-DATA-DEF-PROPS-CONDITIONAL",
    )
    for tag, dest, path in references:
        reference_element(conditional, tag, path, dest=dest)
    return node


def _emit_mapping_set(
    package: ArxmlPackage,
    mapping_set: MappingSet,
    type_registry: DataDescription,
) -> etree._Element:
    """Emit one declared ``mapping_set`` as a ``DATA-TYPE-MAPPING-SET``.

    One ``DATA-TYPE-MAP`` per entry, in model order, each ``DEST`` from the registry lookup; an empty
    ``DATA-TYPE-MAPS`` is not written, and ``MODE-REQUEST-TYPE-MAPS`` never is.

    A map may pair a record or an array with its implementation counterpart; it is refused where ``check-model``
    reports it: :func:`~swcraft_tools.validator.mapped_pointer` (``[constr_1066]``, R4.3.0, normative: an
    application data type is never mapped to a ``DATA_REFERENCE``; R22-11's sub-element extension read as the later
    release it is) and :func:`~swcraft_tools.validator.composite_map_difference`, SWCraft's positional check,
    partial coverage of ``[TPS_SWCT_01191]`` and never a claim of conformance. What that check does not judge
    (member names, scalar representability, swapped members of one shape, an unresolved or stub member) is generated
    as declared.

    Raises:
        ValueError: if either side is undeclared or of a kind that side may not name
            (``rule:mapping-set.unknown-application`` / ``-unknown-implementation``), if the map reaches a pointer
            (``rule:mapping-set.pointer-mapped``) or pairs a composite the positional check refuses
            (``rule:mapping-set.incompatible-composite-map``).
    """

    # Both sides are resolved before the first element is created, so a set with
    # one dangling map leaves nothing behind. The kind tuples, repair sentences
    # and predicates are the validator's own, so `generate arxml` and
    # `check-model` cannot disagree. One cause is one refusal, in the
    # validator's order: a map reaching a pointer is not also judged by shape.
    for entry in mapping_set.maps:
        application = type_registry.application(entry.application)
        if not isinstance(application, MAP_MAY_APPLICATION_KINDS):
            raise ValueError(
                f"Mapping set '{mapping_set.name}' maps '{entry.application}', which is "
                + (f"declared as a '{application.kind}'" if application is not None else "not declared")
                + f"; {MAP_MAY_APPLICATION_REPAIR}"
            )
        implementation = type_registry.implementation(entry.implementation)
        if not isinstance(implementation, MAP_MAY_IMPLEMENTATION_KINDS):
            raise ValueError(
                f"Mapping set '{mapping_set.name}' maps '{entry.application}' onto '{entry.implementation}', "
                + (
                    f"which is declared as a '{implementation.kind}'"
                    if implementation is not None
                    else "which is not declared"
                )
                + f"; {MAP_MAY_IMPLEMENTATION_REPAIR}"
            )
        pointer = mapped_pointer(entry.implementation, type_registry)
        if pointer is not None:
            raise ValueError(
                f"Mapping set '{mapping_set.name}' maps '{entry.application}' onto '{entry.implementation}', which "
                f"reaches the pointer '{pointer[-1]}' ({chain_text(pointer)}); an application type is never mapped "
                "to a pointer — directly, through a reference type or inside an implementation record or array "
                "([constr_1066]; 'swcraft check-model' reports the same model)."
            )
        difference = composite_map_difference(entry.application, entry.implementation, type_registry)
        if difference is not None:
            raise ValueError(
                f"Mapping set '{mapping_set.name}' maps '{entry.application}' onto '{entry.implementation}', which "
                f"SWCraft's positional check of a composite map refuses: {difference}; {COMPOSITE_MAP_REPAIR} "
                "('swcraft check-model' reports the same model)"
            )
    node = package.create_element("DATA-TYPE-MAPPING-SET", mapping_set.name, mapping_set.uuid)
    set_description(node, mapping_set.description)
    if not mapping_set.maps:
        return node
    maps = sub_element(node, "DATA-TYPE-MAPS")
    for entry in mapping_set.maps:
        item = sub_element(maps, "DATA-TYPE-MAP")
        reference_element(
            item,
            "APPLICATION-DATA-TYPE-REF",
            placed_path(HOME_PACKAGE.APPLICATION_TYPES, entry.application),
            dest=application_type_ref_dest(entry.application, type_registry),
        )
        reference_element(
            item,
            "IMPLEMENTATION-DATA-TYPE-REF",
            placed_path(HOME_PACKAGE.IMPLEMENTATION_TYPES, entry.implementation),
            dest=type_ref_dest(entry.implementation, type_registry, implementation=True),
        )
    return node


def emit_mapping_sets(
    package: ArxmlPackage,
    mapping_sets: list[MappingSet],
    type_registry: DataDescription,
) -> None:
    """Emit every declared mapping set into *package*, in reader order.

    Last in ``DataTypes``, in its own layer package after every type a map may
    name, so each reference points backwards.
    """
    for mapping_set in mapping_sets:
        _emit_mapping_set(package, mapping_set, type_registry)


def emit_composite_types(
    package: ArxmlPackage,
    composites: Sequence[DataType],
    type_registry: DataDescription,
) -> list[etree._Element]:
    """Emit every enum/record/array in dependency order.

    A composite follows every other composite it references; the order is an output-order contract the goldens pin.

    Returns:
        Every emitted element, in emission order (an enum contributes two).

    Raises:
        ValueError: if the composites' dependency graph contains a cycle, or any referenced type is undeclared.
    """
    emitted: list[etree._Element] = []
    for dt in topological_sort_data_types(composites, composite_dependencies, "Composite"):
        if isinstance(dt, EnumDataType):
            emitted.extend(_emit_enum_type(package, dt))
        elif isinstance(dt, RecordDataType):
            emitted.append(_emit_record_type(package, dt, type_registry))
        elif isinstance(dt, ArrayDataType):
            emitted.append(_emit_array_type(package, dt, type_registry))
    return emitted


def _emit_unit_element(package: ArxmlPackage, unit: Unit) -> etree._Element:
    """Emit a declared ``unit`` element as a ``UNIT``.

    ``DISPLAY-NAME`` -- first in ``group UNIT`` (XSD 4.2.2 ``:66568``, 4.3.0 ``:76795``) -- is written exactly as
    held, only when not empty. ``FACTOR-SI-TO-UNIT``, ``OFFSET-SI-TO-UNIT`` and ``PHYSICAL-DIMENSION-REF`` are not
    written: the model holds no SI relation.
    """
    node = package.create_element("UNIT", unit.name, unit.uuid)
    set_description(node, unit.description)
    if unit.display_name != "":
        sub_element(node, "DISPLAY-NAME", unit.display_name)
    return node


def _emit_texttable_element(package: ArxmlPackage, compu_method: TextTable) -> etree._Element:
    """Emit a declared ``texttable`` element as a ``TEXTTABLE`` ``COMPU-METHOD``.

    :func:`_emit_text_table`'s shape, the enumeration's own: ``CATEGORY``, one
    closed single-point ``COMPU-SCALE`` per entry, in declaration order, whose
    ``SHORT-LABEL`` and ``VT`` are the entry's ``name`` and whose ``DESC`` is the
    entry's ``description``; the method's own ``DESC`` from its ``description``.
    """
    node = _emit_text_table(package, compu_method.name, compu_method.entries)
    set_uuid(node, compu_method.uuid)
    set_description(node, compu_method.description)
    return node


def _emit_linear_element(package: ArxmlPackage, compu_method: Linear) -> etree._Element:
    """Emit a declared ``linear`` element as a ``LINEAR`` ``COMPU-METHOD``.

    :func:`_emit_linear`'s shape: a ``UNIT-REF`` to the ``unit`` element it names (``[constr_1175]``, SWCT R4.2.2
    ``:16954``, R4.3.0 ``:18398``: a compu method that is not ``TEXTTABLE``, ``BITFIELD_TEXTTABLE`` or ``IDENTICAL``
    refers to a unit), and one ``COMPU-SCALE`` ``[offset, factor]`` over ``[1]``. No scale label: ``[constr_1375]``
    (SWCT R4.2.2 ``:17401`` with Table 5.74, R4.3.0 ``:18891`` with Table 5.78) makes ``CompuScale.shortLabel`` not
    applicable for ``LINEAR`` in both releases.

    **One direction, internal to physical, at both versions.** R4.3.0's Table 5.78 gives both direction cells of
    ``LINEAR`` ``D(1)``, *"either compuPhysToInternal or compuInternalToPhys shall be"* defined. R4.2.2's Table 5.74
    prints ``compuInternalToPhys`` ``D(1)`` with note (1) *"This applies if not already defined by
    compuPhysToInternal"*, and a bare ``D`` in the ``compuPhysToInternal`` cell; the text beside the table (SWCT
    R4.2.2 ``:16923-16929``) says a ``CompuMethod`` is usually defined for one conversion direction only, and that
    for a linear function *"this is sufficient because the inverse function can be derived quite easily"*. The
    writer reads R4.2.2 by that text and the note. **The stated limit**: the bare ``D`` in R4.2.2's
    ``compuPhysToInternal`` cell is not written, and no check here reads that cell; an XSD pass does not reach it
    either (both direction elements are optional in the schema).
    """
    node = _emit_linear(
        package,
        compu_method.name,
        placed_path(HOME_PACKAGE.UNITS, compu_method.unit),
        compu_method.factor,
        compu_method.offset,
        compu_method.limits,
    )
    set_uuid(node, compu_method.uuid)
    set_description(node, compu_method.description)
    return node


def _emit_data_constr_element(package: ArxmlPackage, data_constr: DataConstr) -> etree._Element:
    """Emit a declared ``data_constr`` element as a ``DATA-CONSTR``.

    :func:`_emit_data_constr`'s shape with ``PHYS-CONSTRS``; ``INTERNAL-CONSTRS`` is never written: the element
    holds physical limits only.
    """
    node = _emit_data_constr(
        package, data_constr.name, "PHYS-CONSTRS", data_constr.min, data_constr.max, level=data_constr.level
    )
    set_uuid(node, data_constr.uuid)
    set_description(node, data_constr.description)
    return node


def emit_data_description_elements(document: ArxmlDocument, description: DataDescription) -> None:
    """Emit every declared unit, compu method and data constraint into its layer's package.

    Into ``/DataTypes/Units``, ``/DataTypes/CompuMethods`` or
    ``/DataTypes/Constraints`` (then the element's own ``package``), each layer in
    its reader's order and the three in that order, so every type that names one
    references backwards. **An element no type references is written too**: it is
    declared, and :func:`document._check_package_containment` requires every declared
    element emitted. A layer with no element opens no package.
    """
    for unit in description.units:
        _emit_unit_element(document.home(HOME_PACKAGE.UNITS), unit)
    for compu_method in description.compu_methods:
        # Fail-closed: a compu method kind no arm emits is a writer defect, never left out.
        if isinstance(compu_method, TextTable):
            _emit_texttable_element(document.home(HOME_PACKAGE.COMPU_METHODS), compu_method)
        elif isinstance(compu_method, Linear):
            _emit_linear_element(document.home(HOME_PACKAGE.COMPU_METHODS), compu_method)
        else:
            raise TypeError(f"no emitter writes the compu method kind {type(compu_method).__name__}")
    for data_constr in description.data_constraints:
        _emit_data_constr_element(document.home(HOME_PACKAGE.DATA_CONSTRAINTS), data_constr)
