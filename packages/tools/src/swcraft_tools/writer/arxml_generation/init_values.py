"""The init values: their refusals, the value specifications, the init constants and their references."""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from lxml import etree

from swcraft_tools.data_description import DataDescription
from swcraft_tools.guarantee import required_instance
from swcraft_tools.schema import (
    ApplicationDataType,
    ArrayDataType,
    BaseDataType,
    EnumDataType,
    ExternalDataType,
    ImplementationArrayDataType,
    ImplementationRecordDataType,
    PointerDataType,
    RecordDataType,
    ReferenceDataType,
    SRInterface,
    ValueDataType,
)
from swcraft_tools.validator import (
    NotResolved,
    implementation_table,
    is_unwritable_integer,
    stated_literals,
)
from swcraft_tools.validator.description_elements import chain_text
from swcraft_tools.validator.init_values import external_type_chain, reference_chain_end
from swcraft_tools.writer.arxml_generation.data_types import stated_form_path
from swcraft_tools.writer.arxml_generation.naming import (
    HOME_PACKAGE,
    UNIT_SUFFIX,
    generated_data_type_forms,
    init_constant_name,
    placed_path,
    prototype_type,
    referenced_type,
)
from swcraft_tools.writer.arxml_xml import (
    ArxmlPackage,
    format_init_number,
    reference_element,
    sub_element,
)

if TYPE_CHECKING:
    from swcraft_tools.validator import StatedTable


# ---------------------------------------------------------------------------
# Port-interface emitters
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _InitAt:
    """Where an init-value walk stands.

    Attributes:
        types: the data description the walk looks its types up in.
        path: where this value sits inside the element's ``init``, for the message.
        resolving: the type names already being resolved on this branch.
    """

    types: DataDescription
    path: str
    resolving: tuple[str, ...]


@dataclass(frozen=True)
class _RecordShape:
    """A record's shape, as the walk judges a map against it.

    Attributes:
        type_name: the declared record type.
        noun: ``record`` or ``implementation record``, for the message.
        collection: the field declaring the members, ``fields`` or ``elements``.
        members: each member's name and its declared type.
    """

    type_name: str
    noun: str
    collection: str
    members: Mapping[str, str]


@dataclass(frozen=True)
class _ArrayShape:
    """An array's shape, as the walk judges a list against it.

    Attributes:
        type_name: the declared array type.
        noun: ``array`` or ``implementation array``, for the message.
        length: the declared length.
        element_type: the declared type of each member.
    """

    type_name: str
    noun: str
    length: int
    element_type: str


def init_value_refusals(
    value: object,
    type_name: str,
    type_registry: DataDescription,
    *,
    application: bool,
) -> list[str]:
    """Return every reason this writer cannot spell an element's ``init`` *value* as *type_name*, recursively.

    The fail-closed twin of ``validator.check_init_conformance()``'s walk, restating ``check-model``'s refusals. It
    dispatches on the declared type, never on the value's shape, and abstains wherever the resolution it needs is
    missing (:func:`init_type_resolves` lists the cases). Two refusals are the emitter's own:

    * a ``str`` scalar under a value type (or a reference chain ending in one) that states no table:
      ``interface.init-string-scalar``;
    * an ``int`` this interpreter cannot convert to its decimal string: ``interface.init-unwritable-integer``.

    Args:
        application: the type and its member types are looked up on the application side (else the implementation
            side).

    Returns:
        One sentence per refusal, in walk order, each opening with where it sits (``init``, ``init.x``); empty when
        the value is writable.
    """
    return _init_value_refusals(value, type_name, _InitAt(type_registry, "init", ()), application=application)


def _init_value_refusals(value: object, type_name: str, at: _InitAt, *, application: bool) -> list[str]:
    """Return :func:`init_value_refusals`' refusals for *value* at the position *at*."""
    declared = referenced_type(type_name, at.types, implementation=not application)
    if declared is None or type_name in at.resolving:
        return []
    at = replace(at, resolving=(*at.resolving, type_name))

    if isinstance(declared, ReferenceDataType):
        # A reference type declares no range of its own, so the value is judged
        # at the bottom of the chain: a value type, or an implementation record,
        # array or pointer whose shape the value then takes. A reference type
        # stating a table, itself or along its chain, takes an entry's name.
        table = implementation_table(declared, at.types)
        if table is not None:
            return _init_table_refusals(value, type_name, table, at.path)
        bottom = reference_chain_end(declared, at.types)
        if not isinstance(
            bottom, (ValueDataType, ImplementationRecordDataType, ImplementationArrayDataType, PointerDataType)
        ):
            return []
        return _init_value_refusals(value, bottom.name, at, application=False)

    if isinstance(declared, PointerDataType):
        # A pointer takes no value: an address is the RTE's to supply, and no
        # value specification this writer emits can spell one.
        return [
            f"{at.path} is given a value, but '{type_name}' is a pointer, which takes no init value "
            "(interface.init-shape-mismatch)"
        ]

    if isinstance(declared, ImplementationRecordDataType):
        # The application record's shape over the elements.
        return _init_map_refusals(
            value,
            _RecordShape(
                type_name,
                "implementation record",
                "elements",
                {element.name: element.type for element in declared.elements},
            ),
            _init_member_refusals,
            at,
        )

    if isinstance(declared, ImplementationArrayDataType):
        return _init_list_refusals(
            value,
            _ArrayShape(type_name, "implementation array", declared.length, declared.element_type),
            _init_member_refusals,
            at,
        )

    if isinstance(declared, ApplicationDataType):
        # The value type's three refusals, in its order. The `range` bounds are
        # not judged here (`interface.init-out-of-range` is
        # `check_init_conformance`'s): this walk refuses only what the emitter
        # cannot spell.
        if isinstance(value, (list, dict)):
            return [
                f"{at.path} is {'a list' if isinstance(value, list) else 'a map'}, but '{type_name}' takes a scalar"
            ]
        if isinstance(value, str):
            return [
                f"{at.path} is {value!r}, a string, but '{type_name}' is no enumeration, so its values are numbers "
                f"(interface.init-string-scalar)"
            ]
        return _unwritable_integer_refusal(value, at.path)

    if isinstance(declared, ValueDataType):
        table = implementation_table(declared, at.types)
        if table is not None:
            return _init_table_refusals(value, type_name, table, at.path)
        if not isinstance(at.types.base(declared.base), BaseDataType):
            return []
        if isinstance(value, (list, dict)):
            return [
                f"{at.path} is {'a list' if isinstance(value, list) else 'a map'}, but '{type_name}' takes a scalar"
            ]
        if isinstance(value, str):
            return [
                f"{at.path} is {value!r}, a string, but '{type_name}' references no table, so its values are numbers "
                f"(interface.init-string-scalar)"
            ]
        return _unwritable_integer_refusal(value, at.path)

    if isinstance(declared, EnumDataType):
        # Its own literals, or the entries of the texttable it names; an
        # unresolved table is `rule:data-type.unknown-compu-method`'s, refused first.
        stated = stated_literals(declared, at.types)
        if isinstance(stated, NotResolved):
            return []
        names = [name for name, _value in stated]
        if isinstance(value, str) and value in names:
            return []
        return [f"{at.path} names no literal of enum '{type_name}'; it declares {names}"]

    if isinstance(declared, RecordDataType):
        return _init_map_refusals(
            value,
            _RecordShape(type_name, "record", "fields", {field.name: field.type for field in declared.fields}),
            _init_application_member_refusals,
            at,
        )

    if isinstance(declared, ArrayDataType):
        return _init_list_refusals(
            value,
            _ArrayShape(type_name, "array", declared.length, declared.element_type),
            _init_application_member_refusals,
            at,
        )

    # Only an external type stub reaches here (a base type resolves in
    # `base_types` alone). It abstains rather than raising: a walk that cannot
    # say anything about a value reports nothing about it.
    return []


def _init_table_refusals(value: object, type_name: str, stated: StatedTable, path: str) -> list[str]:
    """Return the refusals for a value under a type that states a table: it must name an entry, as under an enumeration.

    ``validator/init_values._init_table_violations``' refusals, restated: an integer too wide
    to write first, a composite, then anything that names no entry (a number
    among them, which SWCraft reads as no literal).
    """
    names = [entry.name for entry in stated.table.entries]
    unwritable = _unwritable_integer_refusal(value, path)
    if unwritable:
        return unwritable
    if isinstance(value, (list, dict)):
        return [
            f"{path} is {'a list' if isinstance(value, list) else 'a map'}, but '{type_name}' references the table "
            f"'{stated.compu_method_ref}' and takes the name of one of its entries (interface.init-shape-mismatch)"
        ]
    if isinstance(value, str) and value in names:
        return []
    return [
        f"{path} names no entry of the table '{stated.compu_method_ref}' that '{stated.type_name}' references; "
        f"it declares {names} (interface.init-unknown-enum-literal)"
    ]


def _unwritable_integer_refusal(value: object, path: str) -> list[str]:
    """Return ``interface.init-unwritable-integer``'s refusal: an ``int`` this interpreter cannot write in decimal.

    The sentence names the value's bit length, never its digits. Empty for every other value (a ``bool`` included),
    and for every value when ``sys.get_int_max_str_digits() == 0``.
    """

    if not isinstance(value, int) or not is_unwritable_integer(value):
        return []
    return [
        f"{path} is an integer of {value.bit_length()} bits, above this interpreter's "
        f"{sys.get_int_max_str_digits()}-digit limit for writing an integer "
        f"(interface.init-unwritable-integer)"
    ]


def _article(noun: str) -> str:
    """Return ``a record``, ``an array`` or ``an implementation record``."""
    return f"{'an' if noun[0] in 'aeiou' else 'a'} {noun}"


#: How one composite's member is walked: :func:`_init_application_member_refusals` for an
#: application record's or array's, :func:`_init_member_refusals` for an
#: implementation record's or array's.
_InitMemberRefusals = Callable[[object, str, _InitAt], list[str]]


def _init_map_refusals(value: object, shape: _RecordShape, walk: _InitMemberRefusals, at: _InitAt) -> list[str]:
    """Check a map keyed by exactly the declared ``shape.members``, then each member's value, walked by *walk*.

    The record shape for both record kinds (``shape.noun`` ``record`` or
    ``implementation record``, ``shape.collection`` ``fields`` or ``elements``) —
    ``validator/init_values._init_map_violations``' two rules, in the writer's words.
    """
    if not isinstance(value, dict):
        return [f"{at.path} is not a map, but '{shape.type_name}' is {_article(shape.noun)}"]
    missing = sorted(set(shape.members) - set(value))
    undeclared = sorted(set(value) - set(shape.members))
    refusals = []
    if missing or undeclared:
        refusals.append(
            f"{at.path} does not name the {shape.collection} {shape.noun} '{shape.type_name}' declares: "
            f"missing {missing}, undeclared {undeclared}"
        )
    for name, member_type in shape.members.items():
        if name in value:
            refusals.extend(walk(value[name], member_type, replace(at, path=f"{at.path}.{name}")))
    return refusals


def _init_list_refusals(value: object, shape: _ArrayShape, walk: _InitMemberRefusals, at: _InitAt) -> list[str]:
    """Check a list of exactly the declared ``shape.length``, then each member's value, walked by *walk*.

    The array shape for both array kinds (``shape.noun`` ``array`` or ``implementation
    array``) — ``validator/init_values._init_list_violations``' two rules, in the writer's
    words.
    """
    if not isinstance(value, list):
        return [f"{at.path} is not a list, but '{shape.type_name}' is {_article(shape.noun)}"]
    refusals = []
    if len(value) != shape.length:
        refusals.append(
            f"{at.path} has {len(value)} member(s), but {shape.noun} '{shape.type_name}' declares length {shape.length}"
        )
    for index, member in enumerate(value):
        refusals.extend(walk(member, shape.element_type, replace(at, path=f"{at.path}[{index}]")))
    return refusals


def _init_member_refusals(value: object, member_type: str, at: _InitAt) -> list[str]:
    """Check one member of an implementation record's or array's value at *at* against the member's type.

    The writer's half of ``validator/init_values._init_member_violations``: a member typed by
    an external data type stub, directly or through a reference chain, shapes no
    value, so the value is refused under ``interface.init-on-external-type``.
    The chain is the validator's own ``external_type_chain``. Every other
    member is walked by :func:`init_value_refusals`' walk.
    """

    chain = external_type_chain(member_type, at.types, application=False)
    if chain is not None:
        return [
            f"{at.path} sits where the type "
            + chain_text(chain)
            + f" ends at the external type stub '{chain[-1]}', whose content is outside the project, so no value "
            "can be shaped for it (interface.init-on-external-type)"
        ]
    return _init_value_refusals(value, member_type, at, application=False)


def _init_application_member_refusals(value: object, member_type: str, at: _InitAt) -> list[str]:
    """Check one member of a record's or an application array's value at *at* against the member's application type.

    The writer's half of ``validator/init_values._init_application_member_violations``: a
    record field and an array element name an application type, so the walk
    descends on that side.
    """
    return _init_value_refusals(value, member_type, at, application=True)


def init_type_resolves(
    type_name: str | None,
    type_registry: DataDescription,
    resolving: tuple[str, ...] = (),
    *,
    application: bool,
) -> bool:
    """Return whether a value declared as *type_name* can be walked at all.

    The emission-side twin of :func:`init_value_refusals`' abstention, on the same conditions (an undeclared type,
    a value type whose base is not a declared base type, a base type named directly, a type already being resolved).
    An implementation record or array resolves when every member does; a pointer and a stub member resolve. A cycle
    answers ``True`` and stops descending.

    Args:
        resolving: the type names already being resolved on this branch.
        application: the side *type_name* is asked on; the walk stays on it.
    """
    if type_name is None:
        return False
    declared = referenced_type(type_name, type_registry, implementation=not application)
    if declared is None:
        return False
    if type_name in resolving:
        return True
    resolving = (*resolving, type_name)
    if isinstance(declared, BaseDataType):
        return False
    if isinstance(declared, ReferenceDataType):
        # A chain may end at a value type, an implementation composite or a
        # pointer; one ending at an external type stub resolves too, because the
        # value walk refuses it rather than abstaining.
        bottom = reference_chain_end(declared, type_registry)
        if isinstance(bottom, ExternalDataType):
            return True
        return bottom is not None and init_type_resolves(bottom.name, type_registry, resolving, application=False)
    if isinstance(declared, ValueDataType):
        return isinstance(type_registry.base(declared.base), BaseDataType)
    if isinstance(declared, RecordDataType):
        return all(
            init_type_resolves(field.type, type_registry, resolving, application=True) for field in declared.fields
        )
    if isinstance(declared, ArrayDataType):
        return init_type_resolves(declared.element_type, type_registry, resolving, application=True)
    if isinstance(declared, ImplementationRecordDataType):
        return all(
            init_type_resolves(element.type, type_registry, resolving, application=False)
            for element in declared.elements
        )
    if isinstance(declared, ImplementationArrayDataType):
        return init_type_resolves(declared.element_type, type_registry, resolving, application=False)
    # An application type, an enum, an external type stub (a member's, which the
    # value walk refuses) and a pointer (which the value walk refuses): each
    # resolves, so its value is judged rather than skipped without a word.
    return True


#: The precondition :func:`emit_value_specification` reads its value under.
_CONFORMING_VALUE = "init_value_refusals passed the value's shape"


def emit_value_specification(
    parent: etree._Element,
    value: object,
    type_name: str,
    type_registry: DataDescription,
    label: str | None = None,
    *,
    application: bool,
    own: bool,
) -> etree._Element:
    """Emit one value specification for *value* under the declared *type_name*.

    The shape follows the declared type, recursively, never the value's own. Clauses are
    ``AUTOSAR_TPS_SoftwareComponentTemplate``'s, at the releases named:

    * a prototype's own value (*own*) of an application type is an ``APPLICATION-VALUE-SPECIFICATION``
      (``[constr_1221]``, R4.2.2 and R4.3.0: *"If a DataPrototype is typed by an ApplicationPrimitiveDataType its
      initValue shall be provided by an ApplicationValueSpecification"*), shaped by :func:`_emit_application_value`:
      one ``V`` and the type's own ``UNIT-REF`` where it states a unit, never an invented one (a stated
      nonconformance with ``SwValueCont.unit``'s multiplicity 1 that both XSDs admit); no ``SW-ARRAYSIZE``
      (``[constr_2051]``, R4.2.2 and R4.3.0, asks it of the compound categories only);
    * an application type's number as a member stays a ``NUMERICAL-VALUE-SPECIFICATION`` with no unit: no rule
      prescribes a member's form (``[constr_1271]``-``[constr_1274]``, ``[constr_4035]``, R4.2.2 and R4.3.0), and the
      value is read by its type either way (``[TPS_SWCT_01183]``, R4.2.2 and R4.3.0);
    * an enumeration leaf, at any level, is an ``APPLICATION-VALUE-SPECIFICATION`` holding one ``VT``, the literal's
      name, and no ``UNIT-REF``. As the prototype's own value that is ``[constr_1221]``'s second sentence, *"the
      value provided shall match to one of the applicable text values (vt, shortLabel, symbol)"*; as a member it is
      SWCraft's choice, matching R4.3.0's ``[TPS_SWCT_01695]`` (a value against the scales' symbolic names);
    * a value or reference type stating a table, on the type or along its chain, is a ``TEXT-VALUE-SPECIFICATION``
      naming the entry (``[constr_1225]``, R4.2.2 and R4.3.0); any other value, reference or base type is a
      ``NUMERICAL-VALUE-SPECIFICATION`` (``[constr_1385]``, R4.2.2 and R4.3.0: never the application form under an
      implementation type);
    * a record (application or implementation) is a ``RECORD-VALUE-SPECIFICATION`` with one member per field in
      declaration order, an array an ``ARRAY-VALUE-SPECIFICATION`` with one member per index (application types
      ``[constr_1223]``, ``[constr_1224]``; implementation types ``[constr_1272]``, ``[constr_1274]``; R4.2.2 and
      R4.3.0); a reference type takes the form of what its chain ends at.

    A ``bool`` is written ``1``/``0``. ``SHORT-LABEL`` is emitted only for a record member; no ``BINDING-TIME`` is
    written. :func:`init_value_refusals` has already passed on this value.

    Args:
        label: the ``SHORT-LABEL`` to carry, for a record member only.
        own: whether the value is the prototype's own value or a member of a record or array value; it decides the
            leaf's form.
    """
    declared = referenced_type(type_name, type_registry, implementation=not application)
    if declared is None:
        # The value has passed `init_value_refusals`, so its type is declared.
        raise KeyError(type_name)

    if isinstance(declared, (ValueDataType, ReferenceDataType)):
        # A type stating a table, on itself or along its chain, is the
        # implementation type `[constr_1225]` speaks of: its value is a
        # TEXT-VALUE-SPECIFICATION naming the entry, the text the table's scale
        # carries as its VT, so it names exactly one.
        if implementation_table(declared, type_registry) is not None:
            node = sub_element(parent, "TEXT-VALUE-SPECIFICATION")
            if label is not None:
                sub_element(node, "SHORT-LABEL", label)
            sub_element(node, "VALUE", str(value))
            return node

    if isinstance(declared, ReferenceDataType):
        # An alias takes the shape of what its chain ends at; a chain ending at a
        # value type keeps the numerical form below.
        bottom = reference_chain_end(declared, type_registry)
        if isinstance(bottom, (ImplementationRecordDataType, ImplementationArrayDataType)):
            return emit_value_specification(
                parent, value, bottom.name, type_registry, label=label, application=False, own=own
            )

    if isinstance(declared, (RecordDataType, ImplementationRecordDataType)):
        # An implementation record's value takes the application record's shape
        # over its elements: the form AUTOSAR gives a record value under a
        # STRUCTURE-typed prototype.
        members = declared.fields if isinstance(declared, RecordDataType) else declared.elements
        node = sub_element(parent, "RECORD-VALUE-SPECIFICATION")
        if label is not None:
            sub_element(node, "SHORT-LABEL", label)
        fields = sub_element(node, "FIELDS")
        record = required_instance(value, dict, _CONFORMING_VALUE)
        for member in members:
            emit_value_specification(
                fields,
                record[member.name],
                member.type,
                type_registry,
                label=member.name,
                application=application,
                own=False,
            )
        return node

    if isinstance(declared, (ArrayDataType, ImplementationArrayDataType)):
        node = sub_element(parent, "ARRAY-VALUE-SPECIFICATION")
        if label is not None:
            sub_element(node, "SHORT-LABEL", label)
        elements = sub_element(node, "ELEMENTS")
        for member in required_instance(value, list, _CONFORMING_VALUE):
            emit_value_specification(
                elements, member, declared.element_type, type_registry, application=application, own=False
            )
        return node

    # A scalar leaf. A `bool` is mapped to 1/0 here, where the declared type is known
    # (an enumeration leaf below reads no number).
    number = int(value) if isinstance(value, bool) else value

    if isinstance(declared, ApplicationDataType) and own:
        # A prototype's own value of an application primitive that is not an
        # enumeration (`[constr_1221]`), with its type's own unit.
        unit_path = stated_form_path(
            declared, generated_data_type_forms(declared), UNIT_SUFFIX, HOME_PACKAGE.UNITS, declared.unit_ref
        )
        text = format_init_number(required_instance(number, (int, float), _CONFORMING_VALUE))
        return _emit_application_value(parent, label, "V", text, unit_path)

    if isinstance(declared, EnumDataType):
        # The literal's name as the one VT of an application value, at every
        # level, with no unit: an enumeration states none.
        stated = stated_literals(declared, type_registry)
        if isinstance(stated, NotResolved):
            # `_init_refusals` and `rule:data-type.unknown-compu-method` refuse an
            # unresolved table before the first element is emitted.
            raise TypeError(f"enum type '{type_name}' names no texttable to take its init value's literal from")
        if not any(name == value for name, _number in stated):
            # The precondition: `init_value_refusals` has refused a name of no literal.
            raise KeyError(value)
        return _emit_application_value(parent, label, "VT", str(value))

    node = sub_element(parent, "NUMERICAL-VALUE-SPECIFICATION")
    if label is not None:
        sub_element(node, "SHORT-LABEL", label)
    sub_element(node, "VALUE", format_init_number(required_instance(number, (int, float), _CONFORMING_VALUE)))
    return node


def _emit_application_value(
    parent: etree._Element, label: str | None, leaf_tag: str, text: str, unit_path: str | None = None
) -> etree._Element:
    """Emit an ``APPLICATION-VALUE-SPECIFICATION``, the one place its shape is written.

    ``SHORT-LABEL`` first where *label* is given (a record member), ``CATEGORY``
    ``VALUE``, then ``SW-VALUE-CONT`` with, in the schema's order, the ``UNIT-REF``
    *unit_path* names where it is given and ``SW-VALUES-PHYS`` holding one
    *leaf_tag* -- ``V`` with a number's text, or ``VT`` with an enumeration
    literal's name. No ``SW-ARRAYSIZE``.
    """
    node = sub_element(parent, "APPLICATION-VALUE-SPECIFICATION")
    if label is not None:
        sub_element(node, "SHORT-LABEL", label)
    sub_element(node, "CATEGORY", "VALUE")
    content = sub_element(node, "SW-VALUE-CONT")
    if unit_path is not None:
        reference_element(content, "UNIT-REF", unit_path, dest="UNIT")
    sub_element(sub_element(content, "SW-VALUES-PHYS"), leaf_tag, text)
    return node


def emit_init_constants(
    package: ArxmlPackage,
    iface: SRInterface,
    type_registry: DataDescription,
) -> list[etree._Element]:
    """Emit one ``CONSTANT-SPECIFICATION`` per data element carrying an ``init``.

    They land in ``PortInterfaces`` as siblings of the interfaces, emitted just before the interface. Every value is
    checked before the first element is created. An element whose declared type does not resolve is skipped
    (:func:`init_type_resolves`); an ``init`` on an element typed by an external type stub, directly or through a
    reference chain, is refused (``rule:interface.init-on-external-type``).

    Returns:
        The created ``CONSTANT-SPECIFICATION`` elements, in data-element order.

    Raises:
        ValueError: if any declared ``init`` is a value this writer cannot spell, does not fit its declared type, or
            sits on an element whose type ends at an external type stub.
    """

    refusals: list[str] = []
    stubbed: set[str] = set()
    for element in iface.data_elements:
        if element.init is None:
            continue
        element_type, element_application = prototype_type(element)
        chain = external_type_chain(element_type, type_registry, application=element_application)
        if chain is not None:
            stubbed.add(element.name)
            refusals.append(
                f"data element '{element.name}' declares an init, but its type "
                + chain_text(chain)
                + f" ends at the external type stub '{chain[-1]}', whose content is outside the project, "
                "so no value can be shaped for it (interface.init-on-external-type)"
            )

    valued = [
        element
        for element in iface.data_elements
        if element.init is not None
        and element.name not in stubbed
        and init_type_resolves(prototype_type(element)[0], type_registry, application=prototype_type(element)[1])
    ]

    for element in valued:
        element_type, element_application = prototype_type(element)
        refusals.extend(
            f"data element '{element.name}' {refusal}"
            for refusal in init_value_refusals(
                element.init, element_type, type_registry, application=element_application
            )
        )
    if refusals:
        raise ValueError(
            f"Interface '{iface.name}' declares init value(s) this writer cannot emit: " + "; ".join(refusals) + "."
        )

    emitted: list[etree._Element] = []
    for element in valued:
        node = package.create_element("CONSTANT-SPECIFICATION", init_constant_name(iface.name, element.name))
        element_type, element_application = prototype_type(element)
        emit_value_specification(
            sub_element(node, "VALUE-SPEC"),
            element.init,
            element_type,
            type_registry,
            application=element_application,
            own=True,
        )
        emitted.append(node)
    return emitted


def emit_init_value_reference(parent: etree._Element, interface_name: str, data_element: Any) -> etree._Element | None:
    """Emit *data_element*'s ``INIT-VALUE`` reference under *parent*, or nothing.

    ``INIT-VALUE`` / ``CONSTANT-REFERENCE`` / ``CONSTANT-REF`` with ``DEST`` ``CONSTANT-SPECIFICATION``. The caller
    appends it last, the schema position at both versions: after ``TYPE-TREF`` on the prototype, after
    ``HANDLE-TIMEOUT-TYPE`` on a ``NONQUEUED-RECEIVER-COM-SPEC`` and after ``USES-END-TO-END-PROTECTION`` on a
    ``NONQUEUED-SENDER-COM-SPEC`` (4.3.0's ``TIMEOUT-SUBSTITUTION-VALUE`` is not emitted).
    """
    if data_element.init is None:
        return None
    node = sub_element(parent, "INIT-VALUE")
    reference_element(
        sub_element(node, "CONSTANT-REFERENCE"),
        "CONSTANT-REF",
        placed_path(HOME_PACKAGE.PORT_INTERFACES, init_constant_name(interface_name, data_element.name)),
        dest="CONSTANT-SPECIFICATION",
    )
    return node
