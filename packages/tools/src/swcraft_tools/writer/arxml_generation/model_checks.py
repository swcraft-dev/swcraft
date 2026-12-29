"""The model-wide refusals, each run before the emission it guards.

Connectors, compositions, mapping sets, application-type mappings, component types, operation and data
events, port com-specs, variables, exclusive areas, symbols, queued receivers and reads, disabled modes,
service ports, conversion units and the data description elements.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from swcraft_tools import validator
from swcraft_tools.data_description import DataDescription
from swcraft_tools.model_view import ModelInput, ModelView
from swcraft_tools.schema import (
    Composition,
    Connector,
    CSInterface,
    DataType,
    Interface,
    MappingSet,
    OperationEvent,
    SRInterface,
    SWComponent,
    TextTable,
)
from swcraft_tools.validator import (
    SEVERITY_ERROR,
    application_type_double_mappings,
    check_operation_events,
    component_type_claims,
    component_types_package,
    conversion_unit_records,
    data_description_element_records,
    data_description_element_texts,
    data_event_records,
    disabled_mode_records,
    duplicate_uuid_records,
    exclusive_area_records,
    inter_runnable_variable_records,
    port_com_spec_records,
    port_init_records,
    queued_read_records,
    queued_receiver_records,
    runnable_symbol_records,
    service_composition_port_records,
    variable_init_records,
)
from swcraft_tools.validator.compatibility import is_queued
from swcraft_tools.validator.data_types import (
    MAP_APPLICATION_KINDS,
    variable_application_types,
)
from swcraft_tools.validator.init_values import first_elements
from swcraft_tools.writer.arxml_generation.data_types import refuse_unrepresentable_text
from swcraft_tools.writer.arxml_generation.init_values import init_type_resolves, init_value_refusals
from swcraft_tools.writer.arxml_generation.naming import (
    IMPLEMENTATION_SUFFIX,
    check_identifiers,
    package_candidate,
    prototype_type,
    referenced_type,
)

# ---------------------------------------------------------------------------
# Composition and connector emitters
# ---------------------------------------------------------------------------


def check_connector_names(connectors: list[Connector]) -> None:
    """Reject a connector name that is not a legal AUTOSAR ``Identifier``.

    Runs unconditionally, unlike :func:`check_connectors`; duplicates are ``check_connector_consistency``'s.

    Raises:
        ValueError: naming every offending connector.
    """
    check_identifiers(
        (("Connector name", connector.name) for connector in connectors),
        "connectors/",
    )


def check_composition_names(compositions: list[Composition]) -> None:
    """Reject a composition name site that is not a legal AUTOSAR ``Identifier``.

    The layer emits **four** ``SHORT-NAME`` sites -- the composition, each
    boundary port, each member and each delegation -- none with a generated form.
    Sibling uniqueness is :class:`~swcraft_tools.writer.arxml_xml.ShortNameScope`'s,
    at the point of emission.

    Raises:
        ValueError: naming every offending name.
    """
    candidates: list[tuple[str, str]] = []
    for composition in compositions:
        candidates.append(("Composition name", composition.name))
        candidates.extend(package_candidate(f"Composition '{composition.name}'", composition.package))
        for port in composition.ports:
            candidates.append((f"Composition '{composition.name}' port name", port.name))
        for member in composition.members:
            candidates.append((f"Composition '{composition.name}' member name", member.name))
        for delegation in composition.delegations:
            candidates.append((f"Composition '{composition.name}' delegation name", delegation.name))
    check_identifiers(candidates, "compositions/")


def check_mapping_set_names(mapping_sets: list[MappingSet]) -> None:
    """Reject an illegal or duplicated mapping set ``SHORT-NAME``.

    Every set is emitted into ``/DataTypes/MappingSets``; a set and a data type of one name are not siblings, so
    they do not collide.

    **What this does not reach**: whether every application type a component's ports speak is *paired* at all
    (:func:`check_application_type_mappings`), and a name in another package.

    Raises:
        ValueError: naming every offending name and every duplicated one.
    """
    check_identifiers(
        [
            candidate
            for mapping_set in mapping_sets
            for candidate in (
                ("Mapping set name", mapping_set.name),
                *package_candidate(f"Mapping set '{mapping_set.name}'", mapping_set.package),
            )
        ],
        "data_types/mapping_sets/",
    )
    names = [mapping_set.name for mapping_set in mapping_sets]
    duplicates = {name for name in names if names.count(name) > 1}
    if duplicates:
        raise ValueError(f"Duplicate mapping set names in data_types/mapping_sets/: {sorted(duplicates)}")


def check_application_type_mappings(
    swcs: list[SWComponent],
    interfaces: list[Interface],
    data_types: list[DataType],
    mapping_sets: list[MappingSet],
) -> None:
    """Refuse a component whose ports or variables speak an application type or enumeration no named set pairs.

    The fail-closed twin of ``validator.check_application_type_mapping``, so ``generate arxml`` never writes a
    ``[constr_1004]``-violating file ``check-model`` refuses. It runs for a component export too.

    It abstains exactly where the validator's rule does: on a component naming an undeclared set
    (``rule:swc.unknown-mapping-set``), a port naming an undeclared interface, and a type name that resolves to
    nothing or to a kind that is not mapped. What is **not** reached: the abstention itself is written twice and
    pinned by no equality test.

    Raises:
        ValueError: naming every unmapped ``(component, type)`` pair.
    """
    # The must-be-mapped set is the validator's own: a map MAY name a record or
    # an array, but neither must be mapped.

    interface_index: dict[str | None, Interface] = {interface.name: interface for interface in interfaces}
    # The view over this function's own index, last declaration winning as the
    # index always did (`_build_document`'s comment says why that is unobservable).
    type_index = DataDescription.last_declared(data_types)
    set_index = {mapping_set.name: mapping_set for mapping_set in mapping_sets}

    offenders: list[str] = []
    for swc in swcs:
        if any(name not in set_index for name in swc.data_type_mappings):
            continue
        mapped = {entry.application for name in swc.data_type_mappings for entry in set_index[name].maps}
        unmapped: dict[str, None] = {}
        for port in swc.ports:
            interface = interface_index.get(port.interface)
            if interface is None:
                continue
            for type_name in _interface_member_application_types(interface):
                declared = referenced_type(type_name, type_index, implementation=False)
                if not isinstance(declared, MAP_APPLICATION_KINDS):
                    continue
                if type_name not in mapped:
                    unmapped.setdefault(type_name, None)
        # A variable's application type after the ports', in the validator's order.
        for type_name in variable_application_types(swc):
            declared = referenced_type(type_name, type_index, implementation=False)
            if isinstance(declared, MAP_APPLICATION_KINDS) and type_name not in mapped:
                unmapped.setdefault(type_name, None)
        offenders.extend(f"'{swc.name}' speaks '{type_name}'" for type_name in unmapped)

    if offenders:
        raise ValueError(
            "Component(s) speak a physical type no mapping set they name pairs with an implementation "
            "type: " + ", ".join(offenders) + " ('swcraft check-model' reports the same model)."
        )


def check_application_type_double_mappings(swcs: list[SWComponent], mapping_sets: list[MappingSet]) -> None:
    """Refuse a component whose mapping sets pair one application type with two implementation types.

    The fail-closed twin of ``rule:data-type.application-type-double-mapped``: ``[constr_1004]`` allows exactly one
    implementation type per application type in the scope of one atomic component, and the XSD does not catch a
    union of sets that pairs a type two ways.

    Raises:
        ValueError: naming every double-mapped ``(component, type)`` pair.
    """

    set_index = {mapping_set.name: mapping_set for mapping_set in mapping_sets}
    offenders: list[str] = []
    for swc in swcs:
        for application, onto in application_type_double_mappings(swc.data_type_mappings, set_index).items():
            offenders.append(f"'{swc.name}' maps '{application}' onto " + " and ".join(f"'{name}'" for name in onto))
    if offenders:
        raise ValueError(
            "Component(s) whose mapping sets pair one application type with more than one implementation "
            "type, where [constr_1004] allows exactly one: "
            + ", ".join(offenders)
            + " ('swcraft check-model' reports the same model)."
        )


def _interface_member_application_types(interface: Interface) -> Iterator[str]:
    """Yield every application type a port speaking *interface* puts on the bus, in declaration order.

    ``validator/data_types._port_member_application_types``' twin: the module keeps its own
    reading of a field, and the two are pinned equal by
    ``packages/tools/tests/test_arxml_application_types_writer.py``. Only a
    prototype's ``application_type`` is a type a mapping set must pair.
    """
    if isinstance(interface, SRInterface):
        for element in interface.data_elements:
            if element.application_type is not None:
                yield element.application_type
    elif isinstance(interface, CSInterface):
        for operation in interface.operations:
            for argument in operation.arguments:
                if argument.application_type is not None:
                    yield argument.application_type


def check_component_type_names(
    swcs: list[SWComponent],
    compositions: list[Composition],
) -> None:
    """Reject a composition name that a component, or its generated form, claims in the package both are written in.

    ``APPLICATION-SW-COMPONENT-TYPE``, ``SWC-IMPLEMENTATION``, ``SWC-TIMING`` and ``COMPOSITION-SW-COMPONENT-TYPE``
    written in one ``AR-PACKAGE`` share its ``SHORT-NAME`` name space (``[TPS_GST_00018]``, ``[constr_2508]``); in two
    packages they share none. The claims are ``validator.component_type_claims``, the ones
    ``rule:name.duplicate-component-type`` judges, so an external stub claims its own name in ``/ComponentTypes``
    itself and no ``{name}_Implementation``.

    **What this does not reach**: a duplicate *within* one layer (:func:`naming.check_component_names`,
    ``check_composition_consistency``), a case-only pair (``rule:name.name-space-collision``), and every sibling scope
    below the package.

    Raises:
        ValueError: naming every offending composition, what claims its name and the package both are written in
            (``rule:name.duplicate-component-type``, ``rule:name.composition-implementation-collision`` and
            ``rule:name.composition-timing-collision``).
    """
    claims = component_type_claims(swcs)
    collisions: list[str] = []
    for composition in compositions:
        claim = claims.get((composition.package, composition.name))
        if claim is None:
            continue
        if claim.stub:
            what = "the external component stub of that name in swc/, which claims it there whatever its package"
        elif claim.form is None:
            what = "the component of that name in swc/"
        elif claim.form == IMPLEMENTATION_SUFFIX:
            what = f"the SWC-IMPLEMENTATION generated for component '{claim.component}'"
        else:
            what = f"the SWC-TIMING generated for component '{claim.component}'"
        collisions.append(
            f"composition '{composition.name}' and {what}, both in '{component_types_package(composition.package)}'"
        )
    if collisions:
        raise ValueError(
            "Colliding /ComponentTypes SHORT-NAME(s) declared in compositions/: "
            + "; ".join(collisions)
            + ". A composition, a component and a component's generated SWC-IMPLEMENTATION and SWC-TIMING written "
            "in one package cannot share a name ([constr_2508]): set package on one of them (on the composition "
            "beside an external component stub) to write it in another sub-package, or rename one."
        )


def check_connectors(model_root: ModelInput) -> None:
    """Run the connector consistency gate, or raise.

    Called only for a model that **has** connectors.

    Raises:
        ValueError: if any connector is inconsistent, listing every issue.
    """
    result = validator.check_connector_consistency(model_root)
    if not result.consistent:
        raise ValueError("Connector consistency check failed: " + "; ".join(result.issues))


def refuse_operation_event_findings(swcs: list[SWComponent], model_root: ModelInput) -> None:
    """Refuse every operation event ``check-model`` reports, before anything is emitted.

    The predicate is ``validator.check_operation_events`` itself: the resolution family, a ``(port, operation)``
    pair bound twice, and the partial ``[constr_2000]`` comparison of one runnable's operations. Asked only when a
    component declares an operation event.

    What it does **not** refuse, because ``check-model`` does not report it: mixed event kinds, a provided operation
    no runnable serves, the possible errors, the return value, ``errorHandling``, ``serverArgumentImplPolicy`` and
    ``PortDefinedArgumentValues`` of the operations one runnable serves, and a position the comparison does not
    judge.

    Raises:
        ValueError: listing every finding, in ``check-model``'s order and words.
    """
    if not any(
        isinstance(event, OperationEvent) for swc in swcs for runnable in swc.runnables for event in runnable.events
    ):
        return

    result = check_operation_events(model_root)
    if not result.consistent:
        raise ValueError(
            "Operation event check failed ('swcraft check-model' reports the same model): " + "; ".join(result.issues)
        )


def refuse_rule_records(records: list[Any]) -> None:
    """Raise one ``ValueError`` naming every record as ``rule:<id>: <the validator's message>``, or do nothing."""
    if records:
        raise ValueError("; ".join(f"rule:{record.rule}: {record.message}" for record in records))


def refuse_duplicate_uuids(view: ModelView) -> None:
    """Refuse a model in which two elements or members hold one ``uuid``.

    The writer's twin of ``rule:identity.duplicate-uuid``, over the same view, in the validator's words.

    Raises:
        ValueError: listing every holder's finding, ``rule:<id>: <message>`` each.
    """
    refuse_rule_records(duplicate_uuid_records(view))


def check_port_com_specs(
    swcs: list[SWComponent],
    interfaces: list[Interface],
    type_registry: DataDescription,
) -> None:
    """Refuse a ``com_specs`` entry ``check-model`` reports, before any emission.

    The writer's twin of ``rule:swc.port.com-spec-unknown-element``, ``rule:swc.port.com-spec-inapplicable`` and
    ``rule:swc.port.com-spec-on-stub``. A port's own ``init`` is judged by the ``rule:interface.init-*`` rules, then
    asked of :func:`init_value_refusals`; *type_registry* holds the units, compu methods and data constraints
    beside the types, so an enumeration naming a texttable is judged against the table's entries.

    Raises:
        ValueError: listing every finding, ``rule:<id>: <message>`` each, or every port value
            :func:`init_value_refusals` cannot spell.
    """

    rule_records = [*port_com_spec_records(swcs, interfaces), *port_init_records(swcs, interfaces, type_registry)]
    refuse_rule_records(rule_records)
    declared = {iface.name: iface for iface in interfaces}
    refusals: list[str] = []
    for swc in swcs:
        if swc.external:
            continue
        for port in swc.ports:
            interface = declared.get(port.interface) if port.interface is not None else None
            if not isinstance(interface, SRInterface):
                continue
            elements = first_elements(interface)
            for entry in port.com_specs:
                element = elements.get(entry.data_element)
                if entry.init is None or element is None or is_queued(element):
                    continue
                element_type, element_application = prototype_type(element)
                if not init_type_resolves(element_type, type_registry, application=element_application):
                    continue
                refusals.extend(
                    f"SWC '{swc.name}' port '{port.name}' com_specs init value for data element "
                    f"'{entry.data_element}' {refusal}"
                    for refusal in init_value_refusals(
                        entry.init, element_type, type_registry, application=element_application
                    )
                )
    if refusals:
        raise ValueError("Port init value(s) this writer cannot emit: " + "; ".join(refusals) + ".")


def check_inter_runnable_variables(
    swcs: list[SWComponent],
    type_registry: DataDescription,
    mapping_sets: list[MappingSet],
) -> None:
    """Refuse every inter-runnable variable finding ``check-model`` reports, before any emission.

    Reads the validator's own records, so ``generate arxml`` refuses exactly what the gate reports, in its words:

    * ``swc.variable.undeclared-type`` -- a type field naming no declared type;
    * ``swc.variable.pointer-type`` -- ``[constr_1296]``, along the reference chain and through the component's
      mapping sets;
    * ``swc.variable-access.unknown-variable`` -- ``[constr_2026]``, an access naming no variable of its own
      component;
    * the init rules on a variable's ``init``.

    **The warning is not a refusal.** ``swc.variable.read-without-init`` is in ``validator.WARNING_RULES``: a read
    of a variable with no ``init`` generates (``[TPS_SWCT_01522]`` leaves it undefined only if it comes before every
    write, which the model cannot say). Each ``init`` is then asked of :func:`init_value_refusals`.

    Raises:
        ValueError: listing every finding, ``rule:<id>: <message>`` each, or every variable value
            :func:`init_value_refusals` cannot spell.
    """

    records = [
        record
        for record in inter_runnable_variable_records(swcs, type_registry, mapping_sets)
        if record.severity == SEVERITY_ERROR
    ]
    refuse_rule_records([*records, *variable_init_records(swcs, type_registry)])
    refusals: list[str] = []
    for swc in swcs:
        if swc.external:
            continue
        for variable in swc.variables:
            if variable.init is None:
                continue
            variable_type, application = prototype_type(variable)
            if variable_type is None or not init_type_resolves(variable_type, type_registry, application=application):
                continue
            refusals.extend(
                f"SWC '{swc.name}' variable '{variable.name}' init value {refusal}"
                for refusal in init_value_refusals(variable.init, variable_type, type_registry, application=application)
            )
    if refusals:
        raise ValueError("Variable init value(s) this writer cannot emit: " + "; ".join(refusals) + ".")


def check_data_events(swcs: list[SWComponent], interfaces: list[Interface]) -> None:
    """Refuse every data-received event finding ``check-model`` reports, before any emission.

    The twin of the ``rule:swc.data-event.*`` rules: an undeclared port (``[constr_2530]``), a provide port, a
    non-sender/receiver interface, an element the interface or stub does not declare.

    Raises:
        ValueError: listing every finding, ``rule:<id>: <message>`` each.
    """

    refuse_rule_records(data_event_records(swcs, interfaces))


def check_exclusive_areas(swcs: list[SWComponent]) -> None:
    """Refuse every exclusive area finding ``check-model`` reports, before any emission.

    The writer's twin of ``rule:swc.exclusive-area.unknown-area``: a ``can_enter`` or ``runs_inside`` entry naming
    no exclusive area of its own component.

    Raises:
        ValueError: listing every finding, ``rule:<id>: <message>`` each.
    """

    refuse_rule_records(exclusive_area_records(swcs))


def check_runnable_symbols(swcs: list[SWComponent]) -> None:
    """Refuse a runnable ``symbol`` ``check-model`` reports, before any emission.

    The writer's twin of ``rule:swc.runnable.symbol-not-c-identifier`` and ``rule:name.duplicate-runnable-symbol``.

    Raises:
        ValueError: listing every finding, ``rule:<id>: <message>`` each.
    """

    refuse_rule_records(runnable_symbol_records(swcs))


def check_queued_receivers(swcs: list[SWComponent], interfaces: list[Interface]) -> None:
    """Refuse a queued element received with no ``queue_length``, before any emission.

    The writer's twin of ``rule:swc.port.queued-receiver-without-queue-length``.
    ``QueuedReceiverComSpec.queueLength`` is multiplicity 1 with no default (Table 4.62 of SWCT R4.2.2, 4.64 of
    R4.3.0), so the writer can neither invent a length nor, on a component port, drop the element's com-spec
    (``[TPS_SWCT_01219]``).

    Raises:
        ValueError: listing every ``(port, element)`` finding, ``rule:<id>: <message>`` each.
    """

    refuse_rule_records(queued_receiver_records(swcs, interfaces))


def check_disabled_modes(swcs: list[SWComponent], interfaces: list[Interface]) -> None:
    """Refuse a disabled mode it cannot write, before any emission.

    The writer's twin of ``rule:swc.timing_event.disabled-mode-port``: only a require port of the component typed by
    a mode-switch interface stub is writable.

    Raises:
        ValueError: listing every finding, ``rule:<id>: <message>`` each.
    """

    refuse_rule_records(disabled_mode_records(swcs, interfaces))


def check_queued_reads(swcs: list[SWComponent], interfaces: list[Interface]) -> None:
    """Refuse a ``by: value`` read of a queued element, before any emission.

    The writer's twin of ``rule:swc.access.queued-read-by-value`` (``[constr_1277]``, SWCT R4.2.2 ``:25448``, R4.3.0
    ``:28306``).

    Raises:
        ValueError: listing every finding, ``rule:<id>: <message>`` each.
    """

    refuse_rule_records(queued_read_records(swcs, interfaces))


def check_service_composition_ports(compositions: list[Composition], interfaces: list[Interface]) -> None:
    """Refuse a composition port typed by a service interface, before any emission.

    The writer's twin of ``rule:composition.port-service-interface`` (``[constr_1174]``, SWCT R4.2.2 ``:4016``,
    R4.3.0 ``:4369``): a composition port on a service interface is the port ``[constr_1174]`` forbids.

    Raises:
        ValueError: listing every finding, ``rule:<id>: <message>`` each.
    """

    refuse_rule_records(service_composition_port_records(compositions, interfaces))


def check_conversion_units(description: DataDescription) -> None:
    """Refuse an application type with a ``conversion`` and no ``unit``, before any emission.

    The writer's twin of ``rule:data-type.conversion-without-unit``. ``[constr_1175]`` holds at R4.2.2 and R4.3.0
    alike; every declared ``conversion`` is a ``LINEAR`` compu method, which must refer to a unit.

    Raises:
        ValueError: listing every offending type, ``rule:<id>: <message>`` each.
    """

    refuse_rule_records(conversion_unit_records(description))


def check_data_description_elements(description: DataDescription) -> None:
    """Refuse a model breaking a rule of the unit, compu method or data constraint layers, before anything is written.

    Also refuses every free text of a declared element XML 1.0 cannot carry. What it does **not** reach: an
    element's names (:func:`check_data_description_element_names`).

    Raises:
        ValueError: listing every offending record, ``rule:<id>: <message>`` each, or the first text XML 1.0 cannot
            carry.
    """

    refuse_rule_records(data_description_element_records(description))
    for owner, field, text, _subject in data_description_element_texts(description):
        refuse_unrepresentable_text(owner, field, text)


def check_data_description_element_names(description: DataDescription) -> None:
    """Refuse a unit, compu method or data constraint whose emitted name is not a legal AUTOSAR ``Identifier``.

    The writer's twin of ``rule:identifier.declared`` over the three element
    layers, before anything is emitted: each element's ``name`` (its
    ``SHORT-NAME``), its ``package``, and a texttable entry's ``name`` (its
    scale's ``SHORT-LABEL`` and ``VT``, judged as an enumeration literal's is).
    No generated form lengthens any of these names. Duplicates are
    :func:`check_data_description_elements`' refusals.

    Raises:
        ValueError: naming every offending candidate (:func:`check_identifiers`).
    """
    candidates: list[tuple[str, str]] = []
    for unit in description.units:
        candidates.extend(package_candidate(f"Unit '{unit.name}'", unit.package))
        candidates.append(("Unit name", unit.name))
    for compu_method in description.compu_methods:
        candidates.extend(package_candidate(f"Compu method '{compu_method.name}'", compu_method.package))
        candidates.append(("Compu method name", compu_method.name))
        if isinstance(compu_method, TextTable):
            candidates.extend(
                (f"Compu method '{compu_method.name}' entry name", entry.name) for entry in compu_method.entries
            )
    for data_constr in description.data_constraints:
        candidates.extend(package_candidate(f"Data constraint '{data_constr.name}'", data_constr.package))
        candidates.append(("Data constraint name", data_constr.name))
    check_identifiers(candidates, "data_types/")
