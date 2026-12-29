"""The generated ``SHORT-NAME`` forms, the package placement and the name checks.

The name forms the writer generates from declared names (suffixes, prefixes, budgets), the
predicates that say which forms an element generates, the package placement (:data:`HOME_PACKAGE`,
:func:`placed_path`), the type-reference resolution (:func:`resolve_type_ref`) and the checks of
identifiers, data-type, init-constant, access-point, interface and component names.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from contextvars import ContextVar
from typing import NamedTuple

from swcraft_tools.arxml_version import ROOT_PACKAGE_NAMES
from swcraft_tools.data_description import DataDescription
from swcraft_tools.guarantee import required
from swcraft_tools.identifier import IDENTIFIER_PATTERN, MAX_IDENTIFIER_LENGTH, check_identifier
from swcraft_tools.schema import (
    ApplicationDataType,
    ArrayDataType,
    CallReturnedEvent,
    CSArgument,
    CSInterface,
    DataDescriptionElement,
    DataElement,
    DataEvent,
    DataType,
    EnumDataType,
    ExternalDataType,
    ExternalInterface,
    ImplementationArrayDataType,
    ImplementationRecordDataType,
    InitEvent,
    Interface,
    MappingSet,
    OperationEvent,
    PointerDataType,
    RecordDataType,
    ReferenceDataType,
    Runnable,
    SRInterface,
    SWComponent,
    TimingEvent,
    ValueDataType,
    Variable,
)
from swcraft_tools.validator import (
    STUB_MEMBER_LISTS,
    access_point_collision_repair,
    data_description_package_path,
    data_type_layer,
    derived_event_names,
    duplicate_event_names,
    emitted_access_point_names,
    result_point_sites,
    runnable_event_collisions,
    shared_access_point_names,
    stated_access_point_names,
    stub_member_list,
    variable_access_entries,
)
from swcraft_tools.writer.arxml_xml import PackagePlacement

# The writer generates twenty ``SHORT-NAME`` forms from declared names. Each one
# lengthens a declared name, so each is charged against ``MAX_IDENTIFIER_LENGTH``
# where it is emitted; the forms built from two declared names share a joint budget.

#: Suffix of the ``COMPU-METHOD`` generated for each enum.
#: ``arxml_import/type_mapping.py``'s enum reduction keys on this exact name, so
#: it is a contract, not a formatting choice.
COMPU_METHOD_SUFFIX = "_CompuMethod"

#: The ``UNIT``, ``COMPU-METHOD`` and ``DATA-CONSTR`` an
#: ``APPLICATION-PRIMITIVE-DATA-TYPE`` of category ``VALUE`` derives from its
#: own ``SHORT-NAME``. Each lengthens one declared name, so each has a budget of
#: its own: 123 for ``_Unit``, 122 for the other two.
#:
#: ``{name}_CompuMethod`` is the enum's form and a different reservation, so an
#: application type's method is ``{name}_Compu`` and the two can never be one
#: name.
UNIT_SUFFIX = "_Unit"
COMPU_SUFFIX = "_Compu"
RANGE_SUFFIX = "_Range"

#: The generated forms reserved per declared field rather than per kind, as
#: ``(suffix, emitted element, the kind that emits it, the fields any one of
#: which makes the writer emit it)``: the presence rule
#: :func:`generated_data_type_forms` evaluates. A form is declared when any of
#: its fields is set; a guard stricter than that would refuse names generation
#: accepts. One ``_Range`` suffix serves the application type's ``range`` and
#: the value type's ``value_min`` / ``value_max`` (its ``INTERNAL-CONSTRS``), so
#: one rule (``rule:data-type.range-name-collision``) reserves both.
#:
#: Every guard reads this table rather than restating it, except
#: ``validator.py``, for the reason :data:`RESERVED_DATA_TYPE_RULES` states;
#: ``packages/tools/tests/test_validator_identifier.py`` pins that restatement.
RESERVED_DATA_TYPE_FORM_RULES: tuple[tuple[str, str, type[DataType], tuple[str, ...]], ...] = (
    (UNIT_SUFFIX, "UNIT", ApplicationDataType, ("unit",)),
    (COMPU_SUFFIX, "COMPU-METHOD", ApplicationDataType, ("conversion",)),
    (RANGE_SUFFIX, "DATA-CONSTR", ApplicationDataType, ("range",)),
    (RANGE_SUFFIX, "DATA-CONSTR", ValueDataType, ("value_min", "value_max")),
)


def generated_application_forms(application_type: ApplicationDataType) -> frozenset[str]:
    """Return which suffixes *application_type* generates: :func:`generated_data_type_forms`' application half.

    Call :func:`generated_data_type_forms` instead. A blank ``unit`` is no unit; a ``conversion: {}`` is a
    conversion.
    """
    forms: set[str] = set()
    if application_type.unit.strip():
        forms.add(UNIT_SUFFIX)
    if application_type.conversion is not None:
        forms.add(COMPU_SUFFIX)
    if application_type.range is not None:
        forms.add(RANGE_SUFFIX)
    return frozenset(forms)


def generated_data_type_forms(dt: DataType) -> frozenset[str]:
    """Return which of :data:`RESERVED_DATA_TYPE_FORM_RULES`' suffixes *dt* generates.

    An application type's forms, and a value type's ``{name}_Range`` when a ``value_min`` or ``value_max`` is
    declared; every other kind generates none. Both emitters and every reserved-name guard ask this function.
    ``validator.py``'s ``generated_data_type_forms`` restates it, pinned by
    ``packages/tools/tests/test_validator_identifier.py``.
    """
    if isinstance(dt, ApplicationDataType):
        return generated_application_forms(dt)
    if isinstance(dt, ValueDataType) and (dt.value_min is not None or dt.value_max is not None):
        return frozenset({RANGE_SUFFIX})
    return frozenset()


#: Suffix of the ``SWC-INTERNAL-BEHAVIOR`` generated for each component, nested
#: in its ``INTERNAL-BEHAVIORS``; the ``arxml_reader`` traversal keys on it. It
#: is written where the component states no ``behavior_name``
#: (:func:`components._behavior_name`).
INTERNAL_BEHAVIOR_SUFFIX = "_InternalBehavior"

#: Suffix of the ``SWC-IMPLEMENTATION`` generated for each component, a
#: package-level sibling emitted right after it.
IMPLEMENTATION_SUFFIX = "_Implementation"

#: Suffix of the ``SWC-TIMING`` emitted after a component's
#: ``SWC-IMPLEMENTATION`` when a runnable declares a ``wcet``
#: (:func:`emits_swc_timing`). It is not charged by ``rule:identifier.generated``:
#: ``{swc}_Implementation`` is charged on every non-external component and is
#: longer, so it always fails first.
TIMING_SUFFIX = "_Timing"

#: Suffix of the ``EXECUTION-TIME-CONSTRAINT`` emitted in that ``SWC-TIMING``'s
#: ``TIMING-REQUIREMENTS`` for each runnable declaring a ``wcet``; charged by
#: ``rule:identifier.generated`` there. It reserves no package-level name: the
#: ``SWC-TIMING`` holds nothing else, and runnable names are already unique
#: ignoring case in their behaviour.
BUDGET_SUFFIX = "_Budget"

#: ``SHORT-NAME`` prefix of a runnable's ``TIMING-EVENT``.
TIMING_EVENT_PREFIX = "TMT_"

#: ``SHORT-NAME`` prefix of a runnable's ``INIT-EVENT``.
INIT_EVENT_PREFIX = "IT_"

#: ``SHORT-NAME`` prefix of a runnable's ``OPERATION-INVOKED-EVENT``,
#: ``OIT_{port}_{operation}``. Derived from the event's pair rather than the
#: runnable's name, so one event inserted among many renumbers no other; the
#: port and operation names get 123 characters between them, before any suffix
#: ``_unique_event_names`` adds.
OPERATION_EVENT_PREFIX = "OIT_"

#: ``SHORT-NAME`` prefix of a runnable's ``DATA-RECEIVED-EVENT``,
#: ``DRT_{port}_{element}``, derived from the pair as ``OIT_`` is: the port and
#: element names get 123 characters between them, before any suffix
#: ``_unique_event_names`` adds. ``validator.GENERATED_DATA_EVENT_PREFIX``
#: restates it.
DATA_EVENT_PREFIX = "DRT_"

#: Suffix of the ``CONSTANT-SPECIFICATION`` generated for each sender-receiver
#: data element that declares an ``init``: ``{Interface}_{Element}_Init``, built
#: from two declared names.
#:
#: Not ``SR_{Interface}_{Element}_Init``: a sender-receiver interface is often
#: itself named ``SR_…`` and the prefix would read ``SR_SR_…``.
INIT_CONSTANT_SUFFIX = "_Init"

#: ``SHORT-NAME`` prefix of the ``VARIABLE-ACCESS`` a runnable's ``reads`` entry
#: is emitted as, ``R_{port}_{element}``, whatever the receive form: ``by`` is
#: no part of the entry's identity, so only the container differs.
#:
#: The three prefixes are SWCraft's derivation rule; a source file may add a
#: de-duplication suffix of its own to a call point, which SWCraft does not
#: reproduce.
READ_ACCESS_PREFIX = "R_"

#: ``SHORT-NAME`` prefix of the ``VARIABLE-ACCESS`` a runnable's ``writes`` entry
#: is emitted as, ``W_{port}_{element}``.
WRITE_ACCESS_PREFIX = "W_"

#: ``SHORT-NAME`` prefix of the ``SYNCHRONOUS-SERVER-CALL-POINT`` a runnable's
#: ``calls`` entry is emitted as, ``Call_{port}_{operation}``.
CALL_POINT_PREFIX = "Call_"

#: ``SHORT-NAME`` prefix of the ``VARIABLE-ACCESS`` a ``reads_variables`` entry
#: stating no ``name`` is emitted as in ``READ-LOCAL-VARIABLES``,
#: ``RV_{variable}``, budget 125. Its second character ``V`` keeps a derived
#: ``RV_`` name from equalling a derived ``R_`` one in the runnable's name space.
READ_VARIABLE_PREFIX = "RV_"

#: ``SHORT-NAME`` prefix of the ``VARIABLE-ACCESS`` a ``writes_variables`` entry
#: is emitted as in ``WRITTEN-LOCAL-VARIABLES``, ``WV_{variable}``, budget 125.
WRITE_VARIABLE_PREFIX = "WV_"

#: ``SHORT-NAME`` prefix of the ``ASYNCHRONOUS-SERVER-CALL-RESULT-POINT`` an
#: asynchronous call's poll or a ``call_returned`` event is emitted as when it
#: states no ``result``: ``Result_{port}_{operation}``, 120 characters between
#: the two names. Its third character ``s`` keeps it from equalling a derived
#: ``R_`` name. ``validator.GENERATED_RESULT_POINT_PREFIX`` restates it.
RESULT_POINT_PREFIX = "Result_"

#: ``SHORT-NAME`` prefix of the ``ASYNCHRONOUS-SERVER-CALL-RETURNS-EVENT`` a
#: ``call_returned`` event stating no ``name`` is emitted as,
#: ``ASRT_{port}_{operation}``, derived from the pair as ``OIT_`` is: 122
#: characters between the two names, before any suffix ``_unique_event_names``
#: adds. ``validator.GENERATED_RETURNS_EVENT_PREFIX`` restates it.
RETURNS_EVENT_PREFIX = "ASRT_"

#: ``TIMEOUT`` of every ``SYNCHRONOUS-SERVER-CALL-POINT``. The schema makes it
#: optional; it is emitted anyway so the call point states its timeout, and an
#: RTE generator reads ``0`` as "no timeout". ``format_float`` prints it as ``0``.
CALL_POINT_TIMEOUT = 0.0

#: The six access containers of a ``RUNNABLE-ENTITY``, in the order both
#: licensed schemas (4.2.2 and 4.3.0) require: a container after ``SYMBOL``, or
#: ``DATA-SEND-POINTS`` before ``DATA-RECEIVE-POINT-BY-ARGUMENTS``, is refused.
#: The two implicit containers hold ``by: implicit`` entries. A container is
#: emitted only when it has an entry, so a runnable that declares nothing emits
#: no byte for it.
ACCESS_CONTAINER_ORDER = (
    "DATA-READ-ACCESSS",
    "DATA-RECEIVE-POINT-BY-ARGUMENTS",
    "DATA-RECEIVE-POINT-BY-VALUES",
    "DATA-SEND-POINTS",
    "DATA-WRITE-ACCESSS",
    "SERVER-CALL-POINTS",
)

#: The container each read form is emitted in: absent (by argument), ``value``
#: and ``implicit`` -- the ``VariableAccess`` in the role ``dataReadAccess``
#: (``[constr_2002]``, SWCT R4.2.2 ``:25318``, R4.3.0 ``:28436``), the RTE's
#: ``Rte_IRead``.
READ_CONTAINERS: dict[str | None, str] = {
    None: "DATA-RECEIVE-POINT-BY-ARGUMENTS",
    "value": "DATA-RECEIVE-POINT-BY-VALUES",
    "implicit": "DATA-READ-ACCESSS",
}

#: ``QUEUE-LENGTH`` of the default ``SERVER-COM-SPEC``. The model has no field
#: for it, so this is the only value.
SERVER_QUEUE_LENGTH = 1


class ComSpecAttribute(NamedTuple):
    """One multiplicity-1 sender/receiver com-spec attribute a ``port_com_spec`` field carries.

    ``field`` is the ``PortComSpec`` field, ``silent`` the value the writer
    states when the model is silent (the no-mechanism value of an attribute the
    standard gives no default), and ``literals`` the XSD literal of each model
    value of an enumeration, ``None`` for a boolean or a number.
    """

    field: str
    silent: bool | float | str
    literals: Mapping[str, str] | None = None


#: The six ``port_com_spec`` attributes with a silent value, keyed by XSD tag,
#: in the order a non-queued receiver com-spec holds them (XSD 4.2.2 and 4.3.0
#: alike). One table for both directions: :func:`components._emit_com_specs` writes each
#: ``silent`` value where the model is silent, and the importer records a source
#: value only where it differs (``arxml_import.merge.com_spec_values``), so the
#: two cannot disagree about what silent means. A queued receiver's
#: ``QUEUE-LENGTH`` is not here: it is multiplicity 1 with no default, so a
#: model that needs one states it.
COM_SPEC_SILENT_VALUES: dict[str, ComSpecAttribute] = {
    "HANDLE-OUT-OF-RANGE": ComSpecAttribute(
        "handle_out_of_range",
        "none",
        {"none": "NONE", "default": "DEFAULT", "ignore": "IGNORE", "saturate": "SATURATE"},
    ),
    "USES-END-TO-END-PROTECTION": ComSpecAttribute("uses_end_to_end_protection", False),
    "ALIVE-TIMEOUT": ComSpecAttribute("alive_timeout", 0.0),
    "ENABLE-UPDATE": ComSpecAttribute("enable_update", False),
    "HANDLE-NEVER-RECEIVED": ComSpecAttribute("handle_never_received", False),
    "HANDLE-TIMEOUT-TYPE": ComSpecAttribute("handle_timeout_type", "none", {"none": "NONE", "replace": "REPLACE"}),
}

#: A data element's ``sw_impl_policy`` -> its ``SW-IMPL-POLICY`` literal
#: (``SwImplPolicyEnum``, XSD 4.2.2 and 4.3.0). The importer's
#: ``arxml_import.type_mapping._SW_IMPL_POLICY_VALUES`` is this table inverted.
#: ``measurementPoint`` has no row: the model does not carry it.
SW_IMPL_POLICY_LITERALS: dict[str, str] = {"standard": "STANDARD", "queued": "QUEUED"}

#: A data element's ``sw_calibration_access`` ->
#: its ``SW-CALIBRATION-ACCESS`` literal (``SwCalibrationAccessEnum``, Table 5.48
#: of SWCT R4.2.2, 5.49 of R4.3.0). The importer's
#: ``arxml_import.type_mapping._SW_CALIBRATION_ACCESS_VALUES`` is this table
#: inverted.
SW_CALIBRATION_ACCESS_LITERALS: dict[str, str] = {
    "not_accessible": "NOT-ACCESSIBLE",
    "read_only": "READ-ONLY",
    "read_write": "READ-WRITE",
}

#: The only component element this writer emits (:func:`components._check_swc_type` rejects
#: every other ``SWComponent.type``). It is both the element tag and the ``DEST``
#: a composition's ``SW-COMPONENT-PROTOTYPE/TYPE-TREF`` carries.
APPLICATION_SWC_TAG = "APPLICATION-SW-COMPONENT-TYPE"

#: The element tag every declared composition is emitted as, which is also the
#: ``DEST`` a ``SW-COMPONENT-PROTOTYPE/TYPE-TREF`` naming one carries — the
#: composition-side companion of :data:`APPLICATION_SWC_TAG`.
COMPOSITION_SWC_TAG = "COMPOSITION-SW-COMPONENT-TYPE"

#: The element tag each interface kind is emitted as, which is also the ``DEST``
#: a ``PROVIDED-``/``REQUIRED-INTERFACE-TREF`` pointing at it must carry — the
#: interface-side companion of :data:`_TYPE_REF_DEST`.
INTERFACE_REF_DEST: dict[type, str] = {
    SRInterface: "SENDER-RECEIVER-INTERFACE",
    CSInterface: "CLIENT-SERVER-INTERFACE",
}

#: The element tag each declared data type kind is emitted as, which is also the
#: ``DEST`` any ``TYPE-TREF`` pointing at it must carry. Every implementation
#: kind is an ``IMPLEMENTATION-DATA-TYPE`` (the record, array and pointer of
#: their own category). A base type has no row: AUTOSAR types a data prototype
#: by an ``AutosarDataType`` and a ``SwBaseType`` is not one, so the lookup
#: answers ``None`` and every caller turns that into a refusal. The key set is
#: the set :func:`resolve_type_ref` resolves.
_TYPE_REF_DEST: dict[type, str] = {
    ValueDataType: "IMPLEMENTATION-DATA-TYPE",
    ReferenceDataType: "IMPLEMENTATION-DATA-TYPE",
    ImplementationRecordDataType: "IMPLEMENTATION-DATA-TYPE",
    ImplementationArrayDataType: "IMPLEMENTATION-DATA-TYPE",
    PointerDataType: "IMPLEMENTATION-DATA-TYPE",
    ApplicationDataType: "APPLICATION-PRIMITIVE-DATA-TYPE",
    EnumDataType: "APPLICATION-PRIMITIVE-DATA-TYPE",
    RecordDataType: "APPLICATION-RECORD-DATA-TYPE",
    ArrayDataType: "APPLICATION-ARRAY-DATA-TYPE",
}

#: The composite-member twin of :data:`_TYPE_REF_DEST`. An
#: ``APPLICATION-RECORD-ELEMENT``'s and an array ``ELEMENT``'s ``TYPE-TREF`` may
#: only name an ``APPLICATION-*`` type (both licensed schemas enumerate the
#: allowed ``DEST`` values), so the four rows are the four kinds of the
#: ``application_types`` layer. An implementation type's name is an undeclared
#: name of that layer, refused by :func:`data_types._record_field_ref` and
#: :func:`data_types._array_element_ref` before anything is emitted; a base type has no
#: row, for the reason :data:`_TYPE_REF_DEST` gives.
_APPLICATION_TYPE_REF_DEST: dict[type, str] = {
    ApplicationDataType: "APPLICATION-PRIMITIVE-DATA-TYPE",
    EnumDataType: "APPLICATION-PRIMITIVE-DATA-TYPE",
    RecordDataType: "APPLICATION-RECORD-DATA-TYPE",
    ArrayDataType: "APPLICATION-ARRAY-DATA-TYPE",
}

#: The declared kinds a composite member may name, as the
#: ``isinstance`` tuple :func:`resolve_application_type_ref` dispatches on. It is
#: :data:`_APPLICATION_TYPE_REF_DEST`'s key set, written beside it so the two
#: cannot answer differently about one kind.
_APPLICATION_MEMBER_KINDS = (ApplicationDataType, EnumDataType, RecordDataType, ArrayDataType)

#: The ``CATEGORY`` each application kind is emitted with, and so the one a
#: composite member naming it carries (:func:`application_member_category`).
#: Keyed like :data:`_APPLICATION_TYPE_REF_DEST`. The four type emitters and the
#: two member emitters read this one table, so a member's category cannot drift
#: from its type's: ``[constr_1152]`` (SWCT R4.2.2 ``:11938``, R4.3.0
#: ``:12545``) requires an ``ApplicationArrayElement``'s category to be
#: *"identical to the value of category of the AutosarDataType referenced"*.
#: For a record element no such constraint was found; Table 5.7
#: (``[constr_1006]``) defines ``VALUE`` as a single value and ``STRUCTURE`` as
#: one holding further elements, so the same rule is applied to both members.
APPLICATION_CATEGORY: dict[type, str] = {
    ApplicationDataType: "VALUE",
    EnumDataType: "VALUE",
    RecordDataType: "STRUCTURE",
    ArrayDataType: "ARRAY",
}

#: Every data-type ``SHORT-NAME`` the writer generates, as
#: ``(suffix, emitted element, the kinds a base must have)`` — the single
#: statement of what :func:`check_data_type_names` enforces below.
#:
#: The kind scope is the load-bearing part: the writer emits ``{x}_CompuMethod``
#: only for an enum ``x``, so a guard that ignores the base's kind refuses names
#: generation accepts. Every write-path guard reads this table
#: (``writer/write_checks.py``'s ``check_reserved_data_type_name``,
#: ``component_exchange/name_policies.py``'s ``reserved_name_violations``).
#: ``validator.py`` restates the constants because it must stay importable
#: without ``writer``; ``packages/tools/tests/test_validator_name_uniqueness.py``
#: pins the two together.
#:
#: Forms reserved per declared field rather than per kind are
#: :data:`RESERVED_DATA_TYPE_FORM_RULES`, evaluated by
#: :func:`generated_data_type_forms`.
RESERVED_DATA_TYPE_RULES: tuple[tuple[str, str, tuple[type[DataType], ...]], ...] = (
    (COMPU_METHOD_SUFFIX, "COMPU-METHOD", (EnumDataType,)),
)


def check_identifiers(candidates: Iterable[tuple[str, str]], context: str) -> None:
    """Refuse every candidate ``SHORT-NAME`` that is not a legal AUTOSAR ``Identifier``.

    The fail-closed twin of ``validator.check_identifier_conformance()``; both read :mod:`swcraft_tools.identifier`.
    Every offender of one call is batched into one ``ValueError``.

    Args:
        candidates: ``(subject, name)`` pairs, where *name* is the string actually emitted (a generated form in its
            final shape) and *subject* says where it comes from.
        context: the layer directory the message names, relative to the model root and never where the model is
            stored, e.g. ``"swc/"``.

    Raises:
        ValueError: naming every offending candidate, its reason, and the rule.
    """
    offenders = []
    for subject, name in candidates:
        reason = check_identifier(name)
        if reason is not None:
            offenders.append(f"{subject}: '{name}' {reason}")
    if offenders:
        raise ValueError(
            f"Non-conforming SHORT-NAME(s) in {context}: "
            + "; ".join(offenders)
            + f". Every emitted SHORT-NAME must be a legal AUTOSAR Identifier (matching "
            f"{IDENTIFIER_PATTERN}, at most {MAX_IDENTIFIER_LENGTH} characters); "
            "'swcraft check-model' reports every offender with a suggested name."
        )


def package_candidate(owner: str, package: str | None) -> list[tuple[str, str]]:
    """Return the one ``(subject, name)`` candidate an element's declared ``package`` adds, or none.

    The sub-package is a ``SHORT-NAME`` of its own, checked by :func:`check_identifiers` beside the element's name
    (``rule:identifier.declared``).
    """
    return [] if package is None else [(f"{owner} package", package)]


def referenced_type(name: str, type_registry: DataDescription, *, implementation: bool) -> DataType | None:
    """Return the declaration a reference to *name* names, asked of the layer its role targets.

    An implementation role (a reference type's ``base``, an implementation record's or array's element, a pointer's
    target, a map's implementation side, an ``implementation_type``) names an implementation type; an application
    role an application type.
    """
    if implementation:
        return type_registry.implementation(name)
    return type_registry.application(name)


def prototype_type(prototype: DataElement | CSArgument | Variable) -> tuple[str, bool]:
    """Return the type a data element, an argument or a variable states, as ``(name, application)``.

    ``application_type`` when it is set, else ``implementation_type`` (the schema
    admits exactly one): the writer's reading of ``validator.prototype_type_ref``.
    """
    if prototype.application_type is not None:
        return prototype.application_type, True
    return required(prototype.implementation_type, "exactly_one_type_field admits one type"), False


def resolve_type_ref(name: str, type_registry: DataDescription, *, implementation: bool) -> str | None:
    """Resolve a declared data type name to the absolute path it is emitted at.

    A base type resolves to None: a ``SW-BASE-TYPE`` is not an ``AutosarDataType``, so no ``TYPE-TREF`` may name
    one. An external type stub resolves to its ``external_ref`` verbatim.

    Args:
        implementation: *name* fills an implementation role, so it is asked of the implementation side alone; the
            application side otherwise.

    Returns:
        The absolute AUTOSAR path for the named type, or None for an undeclared name or a base type.
    """
    dt = referenced_type(name, type_registry, implementation=implementation)
    if isinstance(dt, ExternalDataType):
        return dt.external_ref
    if dt is not None and type(dt) in _TYPE_REF_DEST:
        return placed_path(home_of(dt), name)
    return None


def type_ref_dest(name: str, type_registry: DataDescription, *, implementation: bool) -> str | None:
    """Return the ``DEST`` a ``TYPE-TREF`` pointing at *name* must carry.

    Returns:
        The referent's element tag, or None for an undeclared name; for an external type stub, its own
        ``external_dest``, verbatim.
    """
    dt = referenced_type(name, type_registry, implementation=implementation)
    if isinstance(dt, ExternalDataType):
        return dt.external_dest
    return _TYPE_REF_DEST.get(type(dt))


def resolve_application_type_ref(name: str, type_registry: DataDescription) -> str | None:
    """Resolve *name* to the path a **composite member** must reference it by.

    AUTOSAR allows only an ``APPLICATION-*`` ``DEST`` on an ``APPLICATION-RECORD-ELEMENT``'s and an array
    ``ELEMENT``'s ``TYPE-TREF``, so a member resolves in the ``application_types`` layer alone.

    Returns:
        The absolute AUTOSAR path, or None for an undeclared name, a base type or an implementation type.
    """
    if isinstance(type_registry.application(name), _APPLICATION_MEMBER_KINDS):
        return placed_path(HOME_PACKAGE.APPLICATION_TYPES, name)
    return None


def application_type_ref_dest(name: str, type_registry: DataDescription) -> str | None:
    """Return the ``DEST`` a composite member's ``TYPE-TREF`` to *name* must carry."""
    return _APPLICATION_TYPE_REF_DEST.get(type(type_registry.application(name)))


def application_member_category(name: str, type_registry: DataDescription) -> str:
    """Return the ``CATEGORY`` of a composite member typed by *name*: its type's category.

    ``VALUE`` for an ``application_type`` or an ``enum``, ``STRUCTURE`` for a ``record``, ``ARRAY`` for an ``array``
    (``[constr_1152]``).

    Raises:
        ValueError: if *name* is not a declared application kind (a last line of defence).
    """
    category = APPLICATION_CATEGORY.get(type(type_registry.application(name)))
    if category is None:
        raise ValueError(f"Data type '{name}' is not declared")
    return category


def check_data_type_names(data_types: list[DataType]) -> None:
    """Reject duplicate declared names and collisions with auto-generated ones.

    The identifier check runs first: a name that is not a legal AUTOSAR
    ``Identifier`` produces schema-invalid ARXML whatever else is true of it,
    and a collision between two illegal names would name the wrong problem. The
    declared name is checked, and so is every generated form the declaration
    mints (:data:`RESERVED_DATA_TYPE_RULES` and
    :func:`generated_data_type_forms`), so no guard here is stricter than the
    emitters.

    Raises:
        ValueError: on a declared or generated name that is not a legal AUTOSAR
            ``Identifier``; on a duplicate declared name in one layer; on a
            declared ``{x}_CompuMethod`` / ``{x}_Unit`` / ``{x}_Compu`` /
            ``{x}_Range`` name of the owner's package that collides with the
            element generated for a type ``{x}`` that mints that form.
    """
    check_identifiers(_identifier_candidates(data_types), "data_types/")
    _check_duplicate_data_type_names(data_types)

    # An external type stub is left out of the collision checks: nothing is
    # emitted for it, so it occupies no SHORT-NAME. A generated form lies in its
    # owner's package, so only a declared type of that package (`home_of`, the
    # validator's answer too) collides with it.
    emitting_types = [dt for dt in data_types if not isinstance(dt, ExternalDataType)]
    _check_compu_method_collisions(data_types, emitting_types)
    _check_form_collisions(data_types, emitting_types)


def _identifier_candidates(data_types: list[DataType]) -> list[tuple[str, str]]:
    """Return each declared and generated data type name to check as an ``Identifier``, with what it names."""
    # A generated form is only checked when the declared name itself conforms:
    # otherwise one bad name is refused twice over, once as itself and once as
    # its generated form.
    identifier_candidates: list[tuple[str, str]] = []
    for dt in data_types:
        if not isinstance(dt, ExternalDataType):  # a stub is emitted nowhere and has no `package`
            identifier_candidates.extend(package_candidate(f"Data type '{dt.name}'", dt.package))
        if check_identifier(dt.name) is not None:
            identifier_candidates.append(("Data type name", dt.name))
            continue
        for suffix, what, base_kinds in RESERVED_DATA_TYPE_RULES:
            if generates_kind_form(dt, base_kinds):
                identifier_candidates.append((f"Data type '{dt.name}' generated {what} name", f"{dt.name}{suffix}"))
        minted = generated_data_type_forms(dt)
        for suffix, what, kind, _fields in RESERVED_DATA_TYPE_FORM_RULES:
            if isinstance(dt, kind) and suffix in minted:
                identifier_candidates.append((f"Data type '{dt.name}' generated {what} name", f"{dt.name}{suffix}"))
    return identifier_candidates


def _check_duplicate_data_type_names(data_types: list[DataType]) -> None:
    """Refuse a data type name declared twice in one layer."""
    # Duplicates are per layer: types of two layers may share a name. The
    # refusal names each name's layer, as the validator's records do.

    _dt_keys = [(data_type_layer(dt), dt.name) for dt in data_types]
    _dt_dups = sorted({key for key in _dt_keys if _dt_keys.count(key) > 1}, key=lambda key: (key[1], key[0]))
    if _dt_dups:
        listed = ", ".join(f"'{name}' ({layer})" for layer, name in _dt_dups)
        raise ValueError(f"Duplicate data type names: {listed}")


def _check_compu_method_collisions(data_types: list[DataType], emitting_types: Sequence[DataType]) -> None:
    """Refuse an emitted type named as the CompuMethod an enumeration of its package generates."""
    _enum_homes = {
        dt.name: home_of(dt) for dt in data_types if generates_kind_form(dt, (EnumDataType,))
    }  # an enumeration naming a texttable generates no form
    _compu_method_collisions = [
        dt.name
        for dt in emitting_types
        if dt.name.endswith(COMPU_METHOD_SUFFIX)
        and _enum_homes.get(dt.name[: -len(COMPU_METHOD_SUFFIX)]) == home_of(dt)
    ]
    if _compu_method_collisions:
        raise ValueError(
            f"Data type name(s) {sorted(_compu_method_collisions)} collide with auto-generated "
            "'{base}_CompuMethod' COMPU-METHOD names. Rename the conflicting types."
        )


def _check_form_collisions(data_types: list[DataType], emitting_types: Sequence[DataType]) -> None:
    """Refuse an emitted type named as a field-scoped form a type of its package generates."""
    # The field-scoped forms: an application type with no `unit` mints no
    # "{x}_Unit", so a declared type of that name collides with nothing.
    _form_elements = dict.fromkeys((suffix, what) for suffix, what, _kind, _fields in RESERVED_DATA_TYPE_FORM_RULES)
    _minted_stems: dict[str, set[tuple[PackagePlacement.Home, str]]] = {
        suffix: set() for suffix, _what in _form_elements
    }
    for dt in data_types:
        for suffix in generated_data_type_forms(dt):
            _minted_stems[suffix].add((home_of(dt), dt.name))
    for suffix, what in _form_elements:
        collisions = [
            dt.name
            for dt in emitting_types
            if dt.name.endswith(suffix) and (home_of(dt), dt.name[: -len(suffix)]) in _minted_stems[suffix]
        ]
        if collisions:
            raise ValueError(
                f"Data type name(s) {sorted(collisions)} collide with auto-generated "
                f"'{{base}}{suffix}' {what} names. Rename the conflicting types."
            )


def init_constant_name(interface_name: str, element_name: str) -> str:
    """Return the ``SHORT-NAME`` of one data element's init constant.

    Not injective: interface ``A_B`` with element ``C`` and interface ``A`` with element ``B_C`` both give
    ``A_B_C_Init`` (``rule:interface.init-constant-name-collision``).
    """
    return f"{interface_name}_{element_name}{INIT_CONSTANT_SUFFIX}"


#: How many characters :func:`init_constant_name` adds to the two declared names
#: it joins: the separating ``_`` and :data:`INIT_CONSTANT_SUFFIX`. The budget is
#: joint: the two names share ``MAX_IDENTIFIER_LENGTH - INIT_CONSTANT_ADDED_LENGTH``
#: = 122 characters.
INIT_CONSTANT_ADDED_LENGTH = len(INIT_CONSTANT_SUFFIX) + 1


def access_point_name(prefix: str, port: str, member: str) -> str:
    """Return the ``SHORT-NAME`` of one runnable access point.

    *prefix* is one of :data:`READ_ACCESS_PREFIX`, :data:`WRITE_ACCESS_PREFIX` and :data:`CALL_POINT_PREFIX`. Not
    injective: port ``a_b`` with element ``c`` and port ``a`` with element ``b_c`` both give ``R_a_b_c``
    (``rule:swc.access.name-collision``).
    """
    return f"{prefix}{port}_{member}"


#: Which of a runnable's three access lists each form is derived from; every
#: guard that must agree about these names takes the prefix from this table.
ACCESS_LIST_PREFIXES: dict[str, str] = {
    "reads": READ_ACCESS_PREFIX,
    "writes": WRITE_ACCESS_PREFIX,
    "calls": CALL_POINT_PREFIX,
}

#: Which of a runnable's two variable access lists each variable access form is
#: derived from, the writer's table that
#: ``validator.GENERATED_VARIABLE_ACCESS_PREFIXES`` restates.
VARIABLE_ACCESS_LIST_PREFIXES: dict[str, str] = {
    "reads_variables": READ_VARIABLE_PREFIX,
    "writes_variables": WRITE_VARIABLE_PREFIX,
}


def access_point_added_length(prefix: str) -> int:
    """Return how many characters :func:`access_point_name` adds to the two names it joins.

    The prefix and the separating ``_``: three for ``R_``/``W_`` and six for
    ``Call_``. The two declared names share
    ``MAX_IDENTIFIER_LENGTH - access_point_added_length(prefix)`` characters,
    125 and 122.
    """
    return len(prefix) + 1


def _init_constant_pairs(interfaces: list[Interface]) -> list[tuple[str, str]]:
    """Return every ``(interface, data element)`` pair the writer derives a constant for.

    Unconditionally, whether or not the element carries an ``init``: a
    conditional reservation would mean that adding the first initial value to
    one interface starts failing generation on a file nobody touched.
    """
    return [
        (iface.name, element.name)
        for iface in interfaces
        if isinstance(iface, SRInterface)
        for element in iface.data_elements
    ]


def _check_init_constant_names(interfaces: list[Interface]) -> None:
    """Reject the init constant form's overflows and its two collisions.

    Runs after :func:`check_interface_names`' identifier check, so every declared name here already conforms.
    Neither collision is renamed or numbered.

    * The joint budget: ``{Interface}_{Element}_Init`` leaves the two names 122 characters between them; the message
      names both and suggests shortening the longer (on a tie, the data element).
    * Constant ↔ interface: the constants are ``PortInterfaces`` siblings of the interfaces.
    * Constant ↔ constant: the derivation is not injective (:func:`init_constant_name`).

    Raises:
        ValueError: on a pair whose derived constant is not a legal AUTOSAR ``Identifier``, on a constant colliding
            with a declared interface name, or on two pairs deriving one constant.
    """
    pairs = _init_constant_pairs(interfaces)
    budget = MAX_IDENTIFIER_LENGTH - INIT_CONSTANT_ADDED_LENGTH

    overflows = []
    for interface_name, element_name in pairs:
        emitted = init_constant_name(interface_name, element_name)
        reason = check_identifier(emitted)
        if reason is None:
            continue
        longer = interface_name if len(interface_name) > len(element_name) else element_name
        allowance = max(1, len(longer) - max(0, len(emitted) - MAX_IDENTIFIER_LENGTH))
        overflows.append(
            f"interface '{interface_name}' data element '{element_name}' generates "
            f"'{emitted}' ({len(emitted)} characters), which {reason} — '{interface_name}' and "
            f"'{element_name}' get {budget} characters between them, so shorten '{longer}' to at "
            f"most {allowance} characters"
        )
    if overflows:
        raise ValueError(
            f"Generated CONSTANT-SPECIFICATION name(s) in interfaces/ are not legal "
            f"AUTOSAR Identifiers: {'; '.join(overflows)}. Rename the conflicting names."
        )

    # An external interface stub emits no `SHORT-NAME`, so it collides with
    # nothing in `PortInterfaces`.
    declared = {iface.name for iface in interfaces if not isinstance(iface, ExternalInterface)}
    owners: dict[str, list[tuple[str, str]]] = {}
    for pair in pairs:
        owners.setdefault(init_constant_name(*pair), []).append(pair)

    against_interfaces = [
        f"'{emitted}' (auto-generated for interface '{pair[0]}' data element '{pair[1]}')"
        for emitted, claimants in sorted(owners.items())
        if emitted in declared
        for pair in claimants[:1]
    ]
    if against_interfaces:
        raise ValueError(
            f"Interface name(s) in interfaces/ collide with auto-generated "
            f"'{{interface}}_{{element}}{INIT_CONSTANT_SUFFIX}' CONSTANT-SPECIFICATION names: "
            f"{', '.join(against_interfaces)}. Rename the conflicting interfaces."
        )

    shared = [
        f"'{emitted}' is derived from "
        + " and ".join(f"interface '{pair[0]}' data element '{pair[1]}'" for pair in claimants)
        for emitted, claimants in sorted(owners.items())
        if len(claimants) > 1
    ]
    if shared:
        raise ValueError(
            f"Two or more data elements in interfaces/ derive one "
            f"CONSTANT-SPECIFICATION SHORT-NAME: {'; '.join(shared)}. An interface name and a data "
            "element name may both contain '_', so the derivation is not injective; rename one of "
            "the conflicting names."
        )


def runnable_access_entries(runnable: Runnable) -> list[tuple[str, str, str, str]]:
    """Return ``(list name, port, member field, member)`` for every entry *runnable* declares.

    The lists are read as named attributes rather than through ``getattr``: the
    coverage oracle binds a field read to the attribute it names.
    """
    entries = [("reads", read.port, "element", read.element) for read in runnable.reads]
    entries += [("writes", write.port, "element", write.element) for write in runnable.writes]
    entries += [("calls", call.port, "operation", call.operation) for call in runnable.calls]
    return entries


def _check_access_point_names(swcs: list[SWComponent]) -> None:
    """Reject the access-point and variable-access forms' overflows and collisions.

    Runs after :func:`_check_component_identifiers`, so every declared port and runnable name here already conforms.
    Every declared entry is checked, whether or not it resolves.

    * The joint budgets: ``R_``/``W_`` leave a port and member name 125 characters between them, ``Call_`` 122. The
      message names both and suggests shortening the longer (on a tie, the member).
    * Access point ↔ access point: the derivation is not injective (:func:`access_point_name`), and every access
      point of a runnable is a ``SHORT-NAME`` sibling of every other. A clash is reported, never renamed.

    Raises:
        ValueError: on an entry whose derived access point is not a legal AUTOSAR ``Identifier``, or on two entries
            of one runnable deriving one.
    """
    # The names compared are the ones generation writes: a stated `name`, else
    # the derived form. A stated name is checked as a declared name; only a
    # derived one is charged a joint budget here.

    overflows: list[str] = []
    shared: list[str] = []
    any_stated = False

    def pair_overflow(subject: str, port_name: str, member: str, emitted: str, prefix: str, tail: str = "") -> None:
        """Record the joint budget's line for a pair form *emitted* from *port_name* and *member* when it is illegal."""
        reason = check_identifier(emitted)
        if reason is None:
            return
        budget = MAX_IDENTIFIER_LENGTH - access_point_added_length(prefix)
        longer = port_name if len(port_name) > len(member) else member
        allowance = max(1, len(longer) - max(0, len(emitted) - MAX_IDENTIFIER_LENGTH))
        overflows.append(
            f"{subject} generates '{emitted}' ({len(emitted)} characters), which {reason} — "
            f"'{port_name}' and '{member}' get {budget} characters between them, so shorten "
            f"'{longer}' to at most {allowance} characters{tail}"
        )

    for swc in swcs:
        for runnable in swc.runnables:
            for (list_name, port_name, _member_field, member), emitted, stated in zip(
                runnable_access_entries(runnable),
                emitted_access_point_names(runnable),
                stated_access_point_names(runnable),
                strict=True,
            ):
                prefix = ACCESS_LIST_PREFIXES[list_name]
                if stated is not None:
                    continue  # written as it is; checked as a declared name by `_check_component_identifiers`
                if check_identifier(port_name) is not None or check_identifier(member) is not None:
                    continue  # already refused as a declared name, or refused by _access_point_plan
                pair_overflow(
                    f"SWC '{swc.name}' runnable '{runnable.name}' {list_name} entry '{port_name}'.'{member}'",
                    port_name,
                    member,
                    emitted,
                    prefix,
                )
            # `RV_`/`WV_`, a single-name form (budget 125), charged only where no
            # name is stated and the variable name conforms: an illegal one is
            # already refused as a declared name (one root cause, one offender).
            for list_name, variable, stated in variable_access_entries(runnable):
                if stated is not None or check_identifier(variable) is not None:
                    continue
                prefix = VARIABLE_ACCESS_LIST_PREFIXES[list_name]
                emitted = f"{prefix}{variable}"
                reason = check_identifier(emitted)
                if reason is None:
                    continue
                overflows.append(
                    f"SWC '{swc.name}' runnable '{runnable.name}' {list_name} entry '{variable}' generates "
                    f"'{emitted}' ({len(emitted)} characters), which {reason} — '{variable}' gets "
                    f"{MAX_IDENTIFIER_LENGTH - len(prefix)} characters, so shorten it to at most "
                    f"{MAX_IDENTIFIER_LENGTH - len(prefix)} characters"
                )
            # `Result_{port}_{operation}` for a result point stating no `result`:
            # a joint budget of 120, charged only when both names conform.
            for words, port_name, operation, stated, _path, stated_field in result_point_sites(swc.name, runnable):
                if stated is not None or check_identifier(port_name) is not None:
                    continue
                if check_identifier(operation) is not None:
                    continue
                pair_overflow(
                    words,
                    port_name,
                    operation,
                    result_point_name(port_name, operation, None),
                    RESULT_POINT_PREFIX,
                    f", or state {stated_field}",
                )
            for emitted, claimants, written in shared_access_point_names(runnable):
                shared.append(
                    f"SWC '{swc.name}' runnable '{runnable.name}': '{emitted}' is "
                    f"{'written for' if written else 'derived from'} {claimants}"
                )
                any_stated = any_stated or written

    if overflows:
        raise ValueError(
            f"Generated access point SHORT-NAME(s) in swc/ are not legal AUTOSAR "
            f"Identifiers: {'; '.join(overflows)}. Rename the conflicting names, or state the entry's name."
        )
    if shared:
        raise ValueError(
            f"Two or more access entries of one runnable in swc/ are written with one access "
            f"point SHORT-NAME: {'; '.join(shared)}. {access_point_collision_repair(any_stated)}"
        )


def _duplicate_names(names: Iterable[str]) -> list[str]:
    """Return the names appearing more than once, sorted: the shared shape of every check below."""
    seen: set[str] = set()
    duplicates: set[str] = set()
    for name in names:
        if name in seen:
            duplicates.add(name)
        seen.add(name)
    return sorted(duplicates)


def check_interface_names(interfaces: list[Interface]) -> None:
    """Reject duplicate interface names, and duplicates *inside* an interface.

    A duplicate data element, operation or argument within one interface breaks ``DATA-ELEMENT-REF`` /
    ``OPERATION-REF``, which resolve to whichever the reader reaches first. Every nested name is also
    identifier-checked; the generated init-constant form is :func:`_check_init_constant_names`'.

    Raises:
        ValueError: on an interface, data element, operation or argument name that is not a legal AUTOSAR
            ``Identifier``; on a duplicate declared interface name; on a duplicate data element, operation or
            argument name within one interface; on a generated init-constant name that is not a legal ``Identifier``
            or collides with an interface or with another constant.
    """

    identifier_candidates: list[tuple[str, str]] = []
    for iface in interfaces:
        identifier_candidates.append(("Interface name", iface.name))
        if isinstance(iface, (SRInterface, CSInterface)):  # a stub is emitted nowhere and has no `package`
            identifier_candidates.extend(package_candidate(f"Interface '{iface.name}'", iface.package))
        if isinstance(iface, SRInterface):
            identifier_candidates.extend(
                (f"Interface '{iface.name}' data element name", element.name) for element in iface.data_elements
            )
        elif isinstance(iface, ExternalInterface):
            # A listed name is written verbatim as the last segment of every
            # member path through the stub (`_member_path`).
            identifier_candidates.extend(
                (f"External interface stub '{iface.name}' {noun} name", member)
                for member_field, (_list, noun, _dest) in STUB_MEMBER_LISTS.items()
                for member in stub_member_list(iface, member_field)
            )
        elif isinstance(iface, CSInterface):
            for operation in iface.operations:
                identifier_candidates.append((f"Interface '{iface.name}' operation name", operation.name))
                identifier_candidates.extend(
                    (f"Interface '{iface.name}' operation '{operation.name}' argument name", argument.name)
                    for argument in operation.arguments
                )
    check_identifiers(identifier_candidates, "interfaces/")

    duplicates = _duplicate_names(iface.name for iface in interfaces)
    if duplicates:
        raise ValueError(f"Duplicate interface names in interfaces/: {sorted(duplicates)}")

    for iface in interfaces:
        if isinstance(iface, SRInterface):
            element_duplicates = _duplicate_names(element.name for element in iface.data_elements)
            if element_duplicates:
                raise ValueError(
                    f"Interface '{iface.name}' in interfaces/ has duplicate data element "
                    f"name(s) {element_duplicates}; data element names must be unique within an interface."
                )
        elif isinstance(iface, CSInterface):
            operation_duplicates = _duplicate_names(operation.name for operation in iface.operations)
            if operation_duplicates:
                raise ValueError(
                    f"Interface '{iface.name}' in interfaces/ has duplicate operation "
                    f"name(s) {operation_duplicates}; operation names must be unique within an interface."
                )
            for operation in iface.operations:
                argument_duplicates = _duplicate_names(argument.name for argument in operation.arguments)
                if argument_duplicates:
                    raise ValueError(
                        f"Interface '{iface.name}' operation '{operation.name}' in "
                        f"interfaces/ has duplicate argument name(s) {argument_duplicates}; "
                        "argument names must be unique within an operation."
                    )

    # Last, so that a duplicate declared name is reported as the duplicate it is
    # rather than as a constant two identical pairs happen to share.
    _check_init_constant_names(interfaces)


def _collect_component_name_candidates(swc: SWComponent, identifier_candidates: list[tuple[str, str]]) -> None:
    """Append to *identifier_candidates* every declared and generated name of *swc* the identifier check covers.

    The component's package, its own name and the generated forms of it, its
    stated behaviour name, the names of its ports, runnables, variables and
    exclusive areas, the stated names of its access points and result points, and
    the ``{runnable}_Budget`` of a runnable that states a ``wcet``. The names of
    its events are :func:`_collect_event_name_candidates`'.

    Args:
        swc: the component read.
        identifier_candidates: the ``(subject, name)`` pairs collected so far,
            appended to in the order the pairs are reported.
    """
    stated_behaviour = swc.behavior_name
    identifier_candidates.extend(package_candidate(f"SWC '{swc.name}'", swc.package))
    if check_identifier(swc.name) is not None:
        identifier_candidates.append(("SWC name", swc.name))
    elif not swc.external:
        # An external stub emits neither form, so checking them would refuse a
        # name generation accepts (a foreign 120-character SHORT-NAME is legal).
        # A stated behaviour name replaces the derived behaviour form.
        generated = ((IMPLEMENTATION_SUFFIX, "SWC-IMPLEMENTATION"),) + (
            ((INTERNAL_BEHAVIOR_SUFFIX, "SWC-INTERNAL-BEHAVIOR"),) if stated_behaviour is None else ()
        )
        identifier_candidates.extend(
            (f"SWC '{swc.name}' generated {element} name", f"{swc.name}{suffix}") for suffix, element in generated
        )
    # A stated SHORT-NAME is written as it is, so it is checked as a declared name.
    if stated_behaviour is not None:
        identifier_candidates.append((f"SWC '{swc.name}' stated SWC-INTERNAL-BEHAVIOR name", stated_behaviour))
    for runnable in swc.runnables:
        identifier_candidates.extend(
            (
                f"SWC '{swc.name}' runnable '{runnable.name}' {list_name} entry '{port_name}'.'{member}' stated name",
                stated,
            )
            for (list_name, port_name, _member_field, member), stated in zip(
                runnable_access_entries(runnable), stated_access_point_names(runnable), strict=True
            )
            if stated is not None
        )
        identifier_candidates.extend(
            (f"{words} stated name", stated)
            for words, _port, _operation, stated, _path, _field in result_point_sites(swc.name, runnable)
            if stated is not None
        )
    # A stub's port emits no SHORT-NAME, but its name is the last segment of
    # every connector end written on it, so it is checked all the same.
    port_subject = "port name (a reference path segment)" if swc.external else "port name"
    identifier_candidates.extend((f"SWC '{swc.name}' {port_subject}", port.name) for port in swc.ports)
    identifier_candidates.extend((f"SWC '{swc.name}' runnable name", runnable.name) for runnable in swc.runnables)
    identifier_candidates.extend((f"SWC '{swc.name}' variable name", variable.name) for variable in swc.variables)
    # An area entry is a reference and mints no SHORT-NAME of its own.
    identifier_candidates.extend((f"SWC '{swc.name}' exclusive area name", area.name) for area in swc.exclusive_areas)
    for runnable in swc.runnables:
        identifier_candidates.extend(
            (f"SWC '{swc.name}' runnable '{runnable.name}' {list_name} entry '{variable}' stated name", stated)
            for list_name, variable, stated in variable_access_entries(runnable)
            if stated is not None
        )
    # `{runnable}_Budget` is charged only where a runnable states `wcet`, so a
    # 122-128-character runnable is legal without a budget. A runnable whose
    # own name is refused is one root cause, reported once.
    identifier_candidates.extend(
        (
            f"SWC '{swc.name}' runnable '{runnable.name}' generated EXECUTION-TIME-CONSTRAINT name",
            f"{runnable.name}{BUDGET_SUFFIX}",
        )
        for runnable in swc.runnables
        if runnable.wcet is not None and not swc.external and check_identifier(runnable.name) is None
    )


def _collect_event_name_candidates(
    swc: SWComponent,
    identifier_candidates: list[tuple[str, str]],
    event_overflows: list[str],
    overflowing_elements: dict[str, None],
) -> None:
    """Append to the accumulators every event name of *swc* the identifier check covers.

    A stated event name is a declared name. A derived name is a candidate when the
    names it derives from conform; an overflowing name from an operation, data or
    call-returned event's own pair is not a candidate but an entry of
    *event_overflows*, with the joint budget and the name to shorten.

    Args:
        swc: the component read.
        identifier_candidates: the ``(subject, name)`` pairs collected so far.
        event_overflows: the sentences of the pair-derived event names that
            overflow.
        overflowing_elements: the kinds of those events, in first-seen order.
    """
    pairs = [(runnable, event) for runnable in swc.runnables for event in runnable.events]
    for (runnable, event), emitted in zip(pairs, derived_event_names(swc), strict=True):
        stated = event.name
        if stated is not None:
            # Written as it is, so checked as a declared name; the derived
            # form it replaces is not written and not checked.
            identifier_candidates.append(
                (f"SWC '{swc.name}' runnable '{runnable.name}' stated {event_element(event)} name", stated)
            )
            continue
        if isinstance(event, OperationEvent | DataEvent | CallReturnedEvent):
            # `OIT_`, `DRT_` and `ASRT_` names are the pair's, not the
            # runnable's: checked only when both names conform, with the
            # overhead read off the final name, since the retroactive counter
            # lengthens both of two pairs deriving one base.
            if isinstance(event, OperationEvent):
                port, member, words = event.port, event.operation, "operation event"
            elif isinstance(event, CallReturnedEvent):
                port, member, words = event.port, event.operation, "call-returned event"
            else:
                port, member, words = event.port, event.element, "data-received event"
            if check_identifier(port) is not None or check_identifier(member) is not None:
                continue  # the declared name is the one to fix; one root cause, one offender
            reason = check_identifier(emitted)
            if reason is None:
                continue
            budget = MAX_IDENTIFIER_LENGTH - (len(emitted) - len(port) - len(member))
            longer = port if len(port) > len(member) else member
            allowance = max(1, len(longer) - max(0, len(emitted) - MAX_IDENTIFIER_LENGTH))
            overflowing_elements.setdefault(event_element(event), None)
            event_overflows.append(
                f"SWC '{swc.name}' runnable '{runnable.name}' {words} '{port}'.'{member}' "
                f"generates '{emitted}' ({len(emitted)} characters), which {reason} — '{port}' and "
                f"'{member}' get {budget} characters between them, so shorten '{longer}' to at "
                f"most {allowance} characters"
            )
            continue
        if check_identifier(runnable.name) is not None:
            continue  # already refused as a runnable name; one root cause, one offender
        identifier_candidates.append(
            (f"SWC '{swc.name}' runnable '{runnable.name}' generated {event_element(event)} name", emitted)
        )


def _check_component_identifiers(swcs: list[SWComponent]) -> None:
    """Refuse a declared or generated component-side name that is not a legal AUTOSAR ``Identifier``.

    Every offender is reported in one batched message; an overflowing event name
    from an event's own pair is its own refusal, after the batched one.

    Args:
        swcs: every component declared under ``model_root/swc/``.

    Raises:
        ValueError: naming the offenders, or the overflowing event names.
    """
    identifier_candidates: list[tuple[str, str]] = []
    event_overflows: list[str] = []
    # The pair-derived event elements that overflow, in first-seen order: the
    # refusal names the kinds it lists.
    overflowing_elements: dict[str, None] = {}
    for swc in swcs:
        _collect_component_name_candidates(swc, identifier_candidates)
        _collect_event_name_candidates(swc, identifier_candidates, event_overflows, overflowing_elements)
    check_identifiers(identifier_candidates, "swc/")
    if event_overflows:
        raise ValueError(
            f"Generated {' and '.join(overflowing_elements)} name(s) in swc/ are not legal AUTOSAR "
            f"Identifiers: {'; '.join(event_overflows)}. Rename the conflicting names, or state the event's name."
        )


def check_component_names(swcs: list[SWComponent]) -> None:
    """Reject duplicate SWC/port/runnable names and collisions with generated names.

    ``{base}_InternalBehavior`` is not reserved: it is nested in its own component. Event names are judged as
    written: a stated name as a declared one, a derived one in its final form only, because
    :func:`components._unique_event_names`' counter is retroactive.

    Raises:
        ValueError: on a declared or generated name that is not a legal AUTOSAR ``Identifier`` (a pair-derived event
            overflow is its own refusal, naming the joint budget and the name to shorten); on a duplicate SWC name,
            or a duplicate port or runnable name within a component; on a runnable name an event is also written
            with, ignoring case; on two events written with one name; on a name colliding with another component's
            ``SWC-IMPLEMENTATION`` or ``SWC-TIMING``; or on the shapes :func:`_check_access_point_names` refuses.
    """

    _check_component_identifiers(swcs)

    names = [swc.name for swc in swcs]
    duplicates = _duplicate_names(names)
    if duplicates:
        raise ValueError(f"Duplicate SWC names in swc/: {sorted(duplicates)}")

    for swc in swcs:
        port_duplicates = _duplicate_names(port.name for port in swc.ports)
        if port_duplicates:
            raise ValueError(
                f"SWC '{swc.name}' in swc/ has duplicate port name(s) "
                f"{port_duplicates}; port names must be unique within a component "
                "(a provide port and a require port of one name are siblings in PORTS)."
            )
        runnable_duplicates = _duplicate_names(runnable.name for runnable in swc.runnables)
        if runnable_duplicates:
            raise ValueError(
                f"SWC '{swc.name}' in swc/ has duplicate runnable name(s) "
                f"{runnable_duplicates}; runnable names must be unique within a component."
            )

    # `rule:name.runnable-event-collision`: a runnable and an event are siblings
    # in one SWC-INTERNAL-BEHAVIOR, but `RUNNABLES` and `EVENTS` have separate
    # `ShortNameScope`s, so neither sees the other.
    event_collisions = [collision.message for swc in swcs for collision in runnable_event_collisions(swc)]
    if event_collisions:
        raise ValueError(
            f"Runnable name(s) in swc/ collide with event SHORT-NAMEs as they are written: "
            f"{'; '.join(event_collisions)}"
        )

    # `rule:name.duplicate-event`: only a stated name can produce it. The
    # `ShortNameScope` over `EVENTS` is the backstop.
    event_duplicates = [duplicate.text for swc in swcs for duplicate in duplicate_event_names(swc)]
    if event_duplicates:
        raise ValueError(f"Event SHORT-NAME(s) in swc/ written more than once: {'; '.join(event_duplicates)}")

    # The base must be a component that actually emits the SWC-IMPLEMENTATION:
    # an external stub emits none, so `Stub_Implementation` is a free name.
    emitting = {swc.name for swc in swcs if not swc.external}
    implementation_collisions = [
        name
        for name in names
        if name.endswith(IMPLEMENTATION_SUFFIX) and name[: -len(IMPLEMENTATION_SUFFIX)] in emitting
    ]
    if implementation_collisions:
        raise ValueError(
            f"SWC name(s) {sorted(implementation_collisions)} collide with auto-generated "
            "'{base}_Implementation' SWC-IMPLEMENTATION names. Rename the conflicting components."
        )

    # `rule:name.swc-timing-collision`: the base must be a component that
    # actually emits the SWC-TIMING (`emits_swc_timing`), so
    # `X_Timing` beside a stub `X`, or beside an `X` no runnable of which
    # declares a `wcet`, is a free name.
    timing_bases = {swc.name for swc in swcs if emits_swc_timing(swc)}
    timing_collisions = [
        name for name in names if name.endswith(TIMING_SUFFIX) and name[: -len(TIMING_SUFFIX)] in timing_bases
    ]
    if timing_collisions:
        raise ValueError(
            f"SWC name(s) {sorted(timing_collisions)} collide with auto-generated "
            "'{base}_Timing' SWC-TIMING names. Rename the conflicting components."
        )

    # Last, so a duplicate declared name is reported as the duplicate it is
    # rather than as an access point two identical entries share.
    _check_access_point_names(swcs)


def event_element(event: TimingEvent | InitEvent | OperationEvent | DataEvent | CallReturnedEvent) -> str:
    """Return the element one event is emitted as: one explicit arm per kind, and no ``else`` meaning ``INIT-EVENT``.

    The one source of each event element's name: the emission, the identifier
    guards here and ``writer/elements.py``'s pass-D guard all read it.
    """
    if isinstance(event, TimingEvent):
        return "TIMING-EVENT"
    if isinstance(event, InitEvent):
        return "INIT-EVENT"
    if isinstance(event, OperationEvent):
        return "OPERATION-INVOKED-EVENT"
    if isinstance(event, DataEvent):
        return "DATA-RECEIVED-EVENT"
    if isinstance(event, CallReturnedEvent):
        return "ASYNCHRONOUS-SERVER-CALL-RETURNS-EVENT"
    raise TypeError(f"an event kind the ARXML writer has not been taught: {type(event).__name__}")


def result_point_name(port: str, operation: str, stated: str | None) -> str:
    """Return a result point's ``SHORT-NAME``: the stated ``result``, else ``Result_{port}_{operation}``.

    ``validator.emitted_result_point_names`` is the same rule; the name guards
    have judged both forms before anything is emitted.
    """
    return stated if stated is not None else f"{RESULT_POINT_PREFIX}{port}_{operation}"


def emits_swc_timing(swc: SWComponent) -> bool:
    """Return whether the writer emits ``{swc}_Timing`` for *swc*.

    A non-external component with at least one runnable declaring a ``wcet``. Every guard that reserves ``_Timing``
    asks it; ``validator.py``'s restatement is pinned to it by ``packages/tools/tests/test_swc_timing_writer.py``.
    """
    return not swc.external and any(runnable.wcet is not None for runnable in swc.runnables)


# ---------------------------------------------------------------------------
# Package placement
# ---------------------------------------------------------------------------

#: The home packages, as a reference names the one it points into: a data description
#: layer's package under ``/DataTypes`` or one of the two other roots. Its members are
#: not strings: a path is joined by :func:`placed_path` alone.
HOME_PACKAGE = PackagePlacement.Home


def home_of(element: DataType | MappingSet | DataDescriptionElement) -> PackagePlacement.Home:
    """Return the home of a data type, a mapping set or a data description element: its layer's package.

    Asked of :func:`~swcraft_tools.validator.data_description_package_path`, so
    the packages ``check-model`` judges and the writer emits into cannot differ.
    """

    return PackagePlacement.Home(data_description_package_path(element))


#: The package placement in force while :func:`document._build_document` runs its passes.
#: A :class:`~contextvars.ContextVar` rather than a parameter, because the references
#: are built deep inside emitters that take no document, and rather than a module
#: global, so two builds in two contexts cannot see each other's table. The default,
#: the empty table, puts every element in its root (an emitter called directly).
PACKAGE_PLACEMENT: ContextVar[PackagePlacement] = ContextVar("swcraft_package_placement", default=PackagePlacement())


def placed_path(home: PackagePlacement.Home, name: str, *, layer: str | None = None) -> str:
    """Return the absolute path of the root-level element *name* of *layer* in *home*, where the placement puts it.

    ``/{home}/{name}``, or ``/{home}/{package}/{name}`` for an element the model places in a sub-package; a
    generated form takes its owner's home, layer and package. The one function that joins a root package and a
    name. *layer* may be left out for a home of one layer, and is required for ``COMPONENT_TYPES``.

    Raises:
        TypeError: for a *home* that is no ``PackagePlacement.Home``, or as ``PackagePlacement.layer_at`` does.
    """
    if not isinstance(home, PackagePlacement.Home):
        raise TypeError(f"placed_path takes a PackagePlacement.Home, a package of {ROOT_PACKAGE_NAMES}, got {home!r}")
    package = PACKAGE_PLACEMENT.get().package_of(home.value, name, layer=layer)
    return f"/{home.value}/{name}" if package is None else f"/{home.value}/{package}/{name}"


# ---------------------------------------------------------------------------
# The data description elements
# ---------------------------------------------------------------------------


def generates_kind_form(dt: object, base_kinds: tuple[type, ...]) -> bool:
    """Return whether *dt* generates the form of a :data:`RESERVED_DATA_TYPE_RULES` row whose kinds are *base_kinds*.

    An element of one of the row's kinds generates it, except an enumeration that names a ``texttable`` by
    ``compu_method_ref``. ``validator.generates_compu_method`` restates it.
    """
    if not isinstance(dt, base_kinds):
        return False
    return not isinstance(dt, EnumDataType) or dt.literals is not None
