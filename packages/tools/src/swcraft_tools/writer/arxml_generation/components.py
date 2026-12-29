"""The component: ports, com-specs, events, access points, result points and the internal behaviour.

Also exclusive areas, inter-runnable variables, the implementation, the timing and :func:`emit_swcs`.

The ``TMT_``/``IT_`` event names, the provide-first port order and the default com-specs are kept because
readers depend on them; ``packages/tools/tests/fixtures/arxml_golden/README.md`` lists each with its consumer.
Not written: ``PORT-API-OPTIONS`` (the model states no port API option, and an absent one means both features
off). ``SYMBOL`` mirrors the runnable's name only where the runnable states no ``symbol``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from lxml import etree

from swcraft_tools.arxml_version import HANDLE_TERMINATION_AND_RESTART_LITERALS
from swcraft_tools.capability_markers import ACCESS_POINTS, SDG_GID, Marker
from swcraft_tools.data_description import DataDescription
from swcraft_tools.execution_budget import parse_budget
from swcraft_tools.schema import (
    ACCESS_LIST_NEEDS,
    INTERFACE_KIND_PROSE,
    CallReturnedEvent,
    CSInterface,
    DataEvent,
    ExternalInterface,
    InitEvent,
    Interface,
    OperationCallRef,
    OperationEvent,
    Port,
    PortComSpec,
    Runnable,
    SRInterface,
    SWComponent,
    TimingEvent,
)
from swcraft_tools.validator import (
    stub_member_miss,
    stub_member_names,
)
from swcraft_tools.writer.arxml_generation.data_types import emit_type_reference, refuse_unrepresentable_text
from swcraft_tools.writer.arxml_generation.init_values import emit_init_value_reference, emit_value_specification
from swcraft_tools.writer.arxml_generation.interfaces import emit_sw_data_def_props
from swcraft_tools.writer.arxml_generation.naming import (
    ACCESS_CONTAINER_ORDER,
    ACCESS_LIST_PREFIXES,
    APPLICATION_SWC_TAG,
    BUDGET_SUFFIX,
    CALL_POINT_TIMEOUT,
    COM_SPEC_SILENT_VALUES,
    DATA_EVENT_PREFIX,
    HOME_PACKAGE,
    IMPLEMENTATION_SUFFIX,
    INIT_EVENT_PREFIX,
    INTERFACE_REF_DEST,
    INTERNAL_BEHAVIOR_SUFFIX,
    OPERATION_EVENT_PREFIX,
    READ_CONTAINERS,
    RETURNS_EVENT_PREFIX,
    SERVER_QUEUE_LENGTH,
    TIMING_EVENT_PREFIX,
    TIMING_SUFFIX,
    VARIABLE_ACCESS_LIST_PREFIXES,
    access_point_name,
    emits_swc_timing,
    event_element,
    placed_path,
    prototype_type,
    result_point_name,
)
from swcraft_tools.writer.arxml_xml import (
    SWC_LAYER,
    ArxmlPackage,
    ShortNameScope,
    format_float,
    named_element,
    reference_element,
    set_description,
    set_uuid,
    sub_element,
)

# ---------------------------------------------------------------------------
# Software-component emitters
# ---------------------------------------------------------------------------


def _check_swc_type(swc: SWComponent) -> None:
    """Reject a component this writer has no element type for.

    ``APPLICATION-SW-COMPONENT-TYPE`` is the only component element it emits.

    Raises:
        ValueError: if ``swc.type`` is not ``application``.
    """
    if swc.type != "application":
        raise ValueError(
            f"SWC type '{swc.type}' is not supported — only 'application' SWCs are generated "
            "(APPLICATION-SW-COMPONENT-TYPE is the only component element the ARXML writer emits)"
        )


def _ordered_ports(swc: SWComponent) -> list[Any]:
    """Return *swc*'s ports provide-first, declaration order kept inside each group.

    The order is load-bearing: ``component_exchange/divergence.py`` applies a
    stable provide-first sort on the way back in to match it, so emitting
    declaration order would stop component round trips being Pydantic-equal.
    """
    return [p for p in swc.ports if p.direction == "provide"] + [p for p in swc.ports if p.direction != "provide"]


def _event_base_name(
    runnable: Runnable, event: TimingEvent | InitEvent | OperationEvent | DataEvent | CallReturnedEvent
) -> str:
    """Return the ``SHORT-NAME`` one event is derived to, before :func:`_unique_event_names` runs.

    ``TMT_``/``IT_`` are named for the runnable; an operation event ``OIT_{port}_{operation}``, a data-received
    event ``DRT_{port}_{element}`` and a call-returned event ``ASRT_{port}_{operation}``. Any other kind raises
    ``TypeError``. This is the **derived** form, written only where the event states no ``name``.
    """
    if isinstance(event, TimingEvent):
        return f"{TIMING_EVENT_PREFIX}{runnable.name}"
    if isinstance(event, InitEvent):
        return f"{INIT_EVENT_PREFIX}{runnable.name}"
    if isinstance(event, OperationEvent):
        return f"{OPERATION_EVENT_PREFIX}{event.port}_{event.operation}"
    if isinstance(event, DataEvent):
        return f"{DATA_EVENT_PREFIX}{event.port}_{event.element}"
    if isinstance(event, CallReturnedEvent):
        return f"{RETURNS_EVENT_PREFIX}{event.port}_{event.operation}"
    raise TypeError(f"an event kind the ARXML writer has not been taught: {type(event).__name__}")


def _unique_event_names(base_names: list[str]) -> list[str]:
    """Resolve colliding event base names into pairwise distinct ones.

    The counter is **retroactive**: the first event to carry a name is renamed
    to ``{base}_0`` when a second one wants the same base, and the second
    becomes ``{base}_1``. Names that already end in ``{base}_{n}`` push the
    counter past ``n``. Both the rename and the new name skip an index already
    taken (else ``["A", "A_0", "A"]`` would give two ``A_0``); the index test is
    ``{base}_`` plus an all-digit remainder, so ``A_12x`` is not index 12.

    The MCP tools allow at most one timing and one init event per runnable, but
    ``generate_arxml()`` reads hand-edited YAML and applies no such guard.

    Returns:
        The final names, in the same order and of the same length. They are
        pairwise distinct.
    """
    names: list[str] = []
    taken: set[str] = set()

    def _free(base: str, start: int) -> str:
        index = start
        while f"{base}_{index}" in taken:
            index += 1
        return f"{base}_{index}"

    for base in base_names:
        prefix = f"{base}_"
        highest = 0
        has_index = False
        collision: int | None = None
        for position, existing in enumerate(names):
            if existing == base:
                collision = position
            elif existing.startswith(prefix) and existing[len(prefix) :].isdigit():
                has_index = True
                highest = max(highest, int(existing[len(prefix) :]))
        if collision is not None:
            taken.discard(names[collision])
            names[collision] = _free(base, 0)
            taken.add(names[collision])
        name = _free(base, highest + 1) if (has_index or collision is not None) else base
        names.append(name)
        taken.add(name)
    return names


#: The attributes of :data:`COM_SPEC_SILENT_VALUES` a ``NONQUEUED-SENDER-COM-SPEC``
#: holds (``group SENDER-COM-SPEC``, XSD 4.2.2 ``:55999``/``:56017``, 4.3.0
#: ``:64748``/``:64766``), in the table's order, which is the XSD's. The other four
#: are a non-queued receiver's alone. They are also the two a queued sender and a
#: queued receiver write: ``group RECEIVER-COM-SPEC`` holds the same two.
_SENDER_SILENT_TAGS = ("HANDLE-OUT-OF-RANGE", "USES-END-TO-END-PROTECTION")


def com_spec_value(entry: PortComSpec | None, tag: str) -> bool | float | str | None:
    """Return the value *entry* states for the com-spec attribute *tag*, or ``None`` when it is silent.

    One named attribute read per tag, never ``getattr`` over
    :data:`COM_SPEC_SILENT_VALUES`' field names: the coverage field oracle binds
    a read to the attribute it names and abstains on a computed one.
    """
    if entry is None:
        return None
    stated: dict[str, bool | float | str | None] = {
        "HANDLE-OUT-OF-RANGE": entry.handle_out_of_range,
        "USES-END-TO-END-PROTECTION": entry.uses_end_to_end_protection,
        "ALIVE-TIMEOUT": entry.alive_timeout,
        "ENABLE-UPDATE": entry.enable_update,
        "HANDLE-NEVER-RECEIVED": entry.handle_never_received,
        "HANDLE-TIMEOUT-TYPE": entry.handle_timeout_type,
    }
    return stated[tag]


def _emit_silent_com_spec_attribute(spec: etree._Element, tag: str, entry: PortComSpec | None = None) -> etree._Element:
    """Append *tag* to *spec* with the value *entry* states, else its :data:`COM_SPEC_SILENT_VALUES` silent value.

    A stated silent value writes the same bytes as silence. An enumeration is written as its XSD literal (``none``
    -> ``NONE``); a boolean and a number through ``format_value``.
    """
    attribute = COM_SPEC_SILENT_VALUES[tag]
    value = com_spec_value(entry, tag)
    if value is None:
        value = attribute.silent
    if attribute.literals is not None:
        value = attribute.literals[str(value)]
    return sub_element(spec, tag, value)


def _port_com_spec_entries(port: Any) -> dict[str, PortComSpec]:
    """Return a component port's ``com_specs`` by data element; empty for a composition port, which carries none.

    A composition port states no com-spec value and writes the silent values.
    The first entry per element wins; a second is
    ``rule:swc.port.com_specs.no-duplicate-entry``'s, refused at load.
    """
    if not isinstance(port, Port):
        return {}
    entries: dict[str, PortComSpec] = {}
    for entry in port.com_specs:
        entries.setdefault(entry.data_element, entry)
    return entries


def _member_path(iface: Interface, member: str) -> str:
    """Return the path of *iface*'s member *member*: under the placed interface, or under a stub's ``external_ref``.

    A member of an **external interface stub** is written
    ``{external_ref}/{member}``, both halves verbatim: the member rules have
    resolved the name against the stub's list before anything is emitted. Every
    site that references a member composes its path here.
    """
    if isinstance(iface, ExternalInterface):
        return f"{iface.external_ref}/{member}"
    return f"{placed_path(HOME_PACKAGE.PORT_INTERFACES, iface.name)}/{member}"


def _emit_com_specs(
    port_node: etree._Element, port: Any, iface: Interface, type_registry: DataDescription | None = None
) -> etree._Element | None:
    """Emit a port's com-specs, or nothing when none is owed.

    One com-spec per interface member, in declaration order; the body follows from the port direction and the
    interface kind. A composition's require port whose every element is queued gets no wrapper at all. SWCT below is
    ``AUTOSAR_TPS_SoftwareComponentTemplate``; every XSD group named is in both ``AUTOSAR_4-2-2.xsd`` and
    ``AUTOSAR_4-3-0.xsd``.

    **A non-queued com-spec ends with its ``INIT-VALUE``** (XSD groups ``NONQUEUED-SENDER-COM-SPEC`` and
    ``NONQUEUED-RECEIVER-COM-SPEC``; 4.3.0's ``TIMEOUT-SUBSTITUTION-VALUE`` follows and is not written). A port
    entry's ``init`` is written in place (:func:`emit_value_specification`): a com-spec's value supersedes the data
    prototype's (SWCT R4.2.2 and R4.3.0 ``[TPS_SWCT_01182]``), and a constant reference and the value in place are one
    value (``ConstantReference``, SWCT R4.2.2 Table 5.123, R4.3.0 Table 5.130), so no constant name is invented.
    Otherwise the element's own reference is repeated (:func:`emit_init_value_reference`), or nothing.

    **The sender-receiver attributes are** :data:`COM_SPEC_SILENT_VALUES`' silent values in the XSD's order (groups
    ``SENDER-COM-SPEC``, ``RECEIVER-COM-SPEC``, ``NONQUEUED-RECEIVER-COM-SPEC``), replaced attribute by attribute by
    the port's ``com_specs`` entry. Each is multiplicity 1 with no default (SWCT R4.2.2 Tables 4.60, 4.61, 4.67;
    R4.3.0 Tables 4.62, 4.63, 4.69, except ``ReceiverComSpec.usesEndToEndProtection``, ``0..1`` there); ``none`` is
    *"A range check is not required"* (R4.2.2 Table 4.71, R4.3.0 Table 4.73) and *"no replacement shall take place"*
    (R4.2.2 Table 4.63, R4.3.0 Table 4.65). **No ``FILTER`` is written**: ``filter`` is ``0..1`` (R4.2.2 Table 4.61,
    R4.3.0 Table 4.63), and ``[constr_1044]`` (SWCT R4.2.2 and R4.3.0) allows a data filter only on *"values with an
    integer base type"*.

    **A queued element takes the queued kinds** (SWCT R4.2.2 and R4.3.0 ``[TPS_SWCT_01219]`` and
    ``[constr_1129]``-``[constr_1132]``): ``QUEUED-SENDER-COM-SPEC`` with the two sender attributes (its own XSD group
    is empty), ``QUEUED-RECEIVER-COM-SPEC`` with the same two and then ``QUEUE-LENGTH`` (``queueLength`` is
    multiplicity 1 with no default, SWCT R4.2.2 Table 4.62, R4.3.0 Table 4.64). Neither has an ``INIT-VALUE``. A queued
    element received with no ``queue_length`` gets no com-spec; :func:`model_checks.check_queued_receivers` refuses
    that on a component port, so only a composition's port reaches it.

    **A port on an external interface stub** gets one com-spec per listed member, by the stub's ``external_dest``:
    server/client for a client-server stub, non-queued sender/receiver with no ``INIT-VALUE`` for a sender-receiver
    one; any other ``DEST`` and an empty list write none. A stub port never gets a queued or a mode-switch com-spec.
    """
    provided = port.direction == "provide"
    specs = sub_element(port_node, "PROVIDED-COM-SPECS" if provided else "REQUIRED-COM-SPECS")
    if isinstance(iface, SRInterface):
        entries = _port_com_spec_entries(port)
        for data_element in iface.data_elements:
            entry = entries.get(data_element.name)
            queued = data_element.sw_impl_policy == "queued"
            queue_length = None if entry is None else entry.queue_length
            if queued and not provided and queue_length is None:
                continue
            path = _member_path(iface, data_element.name)
            if queued:
                spec = sub_element(specs, "QUEUED-SENDER-COM-SPEC" if provided else "QUEUED-RECEIVER-COM-SPEC")
            else:
                spec = sub_element(specs, "NONQUEUED-SENDER-COM-SPEC" if provided else "NONQUEUED-RECEIVER-COM-SPEC")
            reference_element(spec, "DATA-ELEMENT-REF", path, dest="VARIABLE-DATA-PROTOTYPE")
            for tag in _SENDER_SILENT_TAGS if provided or queued else COM_SPEC_SILENT_VALUES:
                _emit_silent_com_spec_attribute(spec, tag, entry)
            if queued:
                if queue_length is not None:
                    sub_element(spec, "QUEUE-LENGTH", queue_length)
                continue
            if entry is not None and entry.init is not None:
                # `_emit_swc` refuses a port init with no declared types before
                # anything is emitted, and a composition's port carries no
                # `com_specs`, so this holds by construction.
                assert type_registry is not None
                element_type, element_application = prototype_type(data_element)
                emit_value_specification(
                    sub_element(spec, "INIT-VALUE"),
                    entry.init,
                    element_type,
                    type_registry,
                    application=element_application,
                    own=True,
                )
            else:
                emit_init_value_reference(spec, iface.name, data_element)
    elif isinstance(iface, CSInterface):
        for operation in iface.operations:
            _emit_operation_com_spec(specs, provided, _member_path(iface, operation.name))
    elif isinstance(iface, ExternalInterface):
        # Branch on the DEST, never on which list is non-empty:
        # `rule:interfaces.external_interface.member-kind` has refused a list the
        # DEST does not admit at load.
        if iface.external_dest == INTERFACE_REF_DEST[CSInterface]:
            for operation_name in iface.operations:
                _emit_operation_com_spec(specs, provided, _member_path(iface, operation_name))
        elif iface.external_dest == INTERFACE_REF_DEST[SRInterface]:
            entries = _port_com_spec_entries(port)
            for element_name in iface.data_elements:
                spec = sub_element(specs, "NONQUEUED-SENDER-COM-SPEC" if provided else "NONQUEUED-RECEIVER-COM-SPEC")
                reference_element(
                    spec, "DATA-ELEMENT-REF", _member_path(iface, element_name), dest="VARIABLE-DATA-PROTOTYPE"
                )
                for tag in _SENDER_SILENT_TAGS if provided else COM_SPEC_SILENT_VALUES:
                    _emit_silent_com_spec_attribute(spec, tag, entries.get(element_name))
    if len(specs) == 0:
        port_node.remove(specs)
        return None
    return specs


def _emit_operation_com_spec(specs: etree._Element, provided: bool, path: str) -> etree._Element:
    """Append one ``SERVER-COM-SPEC`` (a provide port) or ``CLIENT-COM-SPEC`` (a require port) for *path*.

    A server com-spec states ``QUEUE-LENGTH`` :data:`SERVER_QUEUE_LENGTH`;
    a client com-spec holds its ``OPERATION-REF`` alone.
    """
    spec = sub_element(specs, "SERVER-COM-SPEC" if provided else "CLIENT-COM-SPEC")
    reference_element(spec, "OPERATION-REF", path, dest="CLIENT-SERVER-OPERATION")
    if provided:
        sub_element(spec, "QUEUE-LENGTH", SERVER_QUEUE_LENGTH)
    return spec


def emit_port(
    scope: ShortNameScope, port: Any, iface: Interface, type_registry: DataDescription | None = None
) -> etree._Element:
    """Emit one ``P-PORT-PROTOTYPE``/``R-PORT-PROTOTYPE`` into *scope*'s ``PORTS``.

    The scope rather than the bare ``PORTS`` element is the parameter because a
    provide port and a require port of the same name are siblings there, and
    ``PORT-REF``/``TARGET-P-PORT-REF`` cannot tell them apart.

    A port on an **external interface stub** carries the stub's ``external_ref``
    as its ``…-INTERFACE-TREF`` text and its ``external_dest`` as the ``DEST``,
    verbatim: the source export's own reference.
    :func:`~swcraft_tools.writer.composition_structure.check_external_stubs`
    has refused a malformed pair before anything is emitted.

    *type_registry* shapes a component port's own ``init``; a composition's port
    carries no ``com_specs`` and passes none. The caller, which knows the port's kind,
    sets its ``UUID``.
    """
    provided = port.direction == "provide"
    node = scope.create("P-PORT-PROTOTYPE" if provided else "R-PORT-PROTOTYPE", port.name)
    set_description(node, port.description)
    _emit_com_specs(node, port, iface, type_registry)
    if isinstance(iface, ExternalInterface):
        path, dest = iface.external_ref, iface.external_dest
    else:
        path, dest = placed_path(HOME_PACKAGE.PORT_INTERFACES, iface.name), INTERFACE_REF_DEST[type(iface)]
    reference_element(
        node,
        "PROVIDED-INTERFACE-TREF" if provided else "REQUIRED-INTERFACE-TREF",
        path,
        dest=dest,
    )
    return node


def _emit_events(
    behavior: etree._Element,
    swc: SWComponent,
    behavior_path: str,
    port_interfaces: dict[str, tuple[Any, Interface]],
) -> etree._Element | None:
    """Emit ``EVENTS`` for every runnable's declared events, or nothing.

    Events are interleaved per runnable, in declaration order. An event that states a ``name`` is written with it;
    every other takes its derived name, counted over **every** event's base name, so no derived name moves.

    After ``START-ON-EVENT-REF``, an ``OPERATION-INVOKED-EVENT`` carries its ``OPERATION-IREF``, a
    ``DATA-RECEIVED-EVENT`` its ``DATA-IREF`` (``REFERRABLE``, ``RTE-EVENT``, then ``DATA-RECEIVED-EVENT``, one
    order at 4.2.2 and 4.3.0), an ``ASYNCHRONOUS-SERVER-CALL-RETURNS-EVENT`` its ``EVENT-SOURCE-REF`` to the result
    point on the runnable it starts. A timing and a data-received event's ``disabled_modes`` precede
    ``START-ON-EVENT-REF``. No ``DESC``, ``CATEGORY``, ``ACTIVATION-REASON-REPRESENTATION-REF`` or
    ``VARIATION-POINT`` is written: the model has no field for them and the standard gives none a default. Mixed
    event kinds are emitted as written, not judged.

    Returns:
        The ``EVENTS`` element, or None when no runnable declares an event.
    """
    pending = [(runnable, event) for runnable in swc.runnables for event in runnable.events]
    if not pending:
        return None
    derived = _unique_event_names([_event_base_name(runnable, event) for runnable, event in pending])
    # The component's placed path, which an event's own port is named under --
    # the operation event's provide port and the data-received event's require port.
    component_path = placed_path(HOME_PACKAGE.COMPONENT_TYPES, swc.name, layer=SWC_LAYER)
    events = sub_element(behavior, "EVENTS")
    scope = ShortNameScope(events, f"EVENTS of SWC {swc.name!r}")
    for (runnable, event), name in zip(pending, derived, strict=True):
        node = scope.create(event_element(event), name if event.name is None else event.name, event.uuid)
        if isinstance(event, TimingEvent | DataEvent):
            _emit_disabled_modes(node, swc, event)
        reference_element(node, "START-ON-EVENT-REF", f"{behavior_path}/{runnable.name}", dest="RUNNABLE-ENTITY")
        if isinstance(event, TimingEvent):
            sub_element(node, "PERIOD", format_float(event.period))
        elif isinstance(event, DataEvent):
            # `DATA-IREF`, an `R-VARIABLE-IN-ATOMIC-SWC-INSTANCE-REF`: the
            # component's own require port, then the port's interface's data
            # element -- under a stub's `external_ref` for an interface stub.
            iref = sub_element(node, "DATA-IREF")
            reference_element(
                iref,
                "CONTEXT-R-PORT-REF",
                f"{component_path}/{event.port}",
                dest="R-PORT-PROTOTYPE",
            )
            reference_element(
                iref,
                "TARGET-DATA-ELEMENT-REF",
                _member_path(port_interfaces[event.port][1], event.element),
                dest="VARIABLE-DATA-PROTOTYPE",
            )
        elif isinstance(event, OperationEvent):
            iref = sub_element(node, "OPERATION-IREF")
            reference_element(
                iref,
                "CONTEXT-P-PORT-REF",
                f"{component_path}/{event.port}",
                dest="P-PORT-PROTOTYPE",
            )
            reference_element(
                iref,
                "TARGET-PROVIDED-OPERATION-REF",
                _member_path(port_interfaces[event.port][1], event.operation),
                dest="CLIENT-SERVER-OPERATION",
            )
        elif isinstance(event, CallReturnedEvent):
            # `EVENT-SOURCE-REF`, after `group RTE-EVENT`, names the result point
            # `_emit_result_points` writes on this same runnable.
            reference_element(
                node,
                "EVENT-SOURCE-REF",
                f"{behavior_path}/{runnable.name}/{result_point_name(event.port, event.operation, event.result)}",
                dest="ASYNCHRONOUS-SERVER-CALL-RESULT-POINT",
            )
    return events


def _emit_disabled_modes(
    node: etree._Element, swc: SWComponent, event: TimingEvent | DataEvent
) -> etree._Element | None:
    """Emit an event's ``DISABLED-MODE-IREFS``, or nothing for an event with none.

    ``RTEEvent.disabledMode`` is an instance reference ``*`` (Table 7.8 of SWCT R4.2.2), and the ``RTE-EVENT`` group
    puts ``DISABLED-MODE-IREFS`` before ``START-ON-EVENT-REF`` (XSD 4.2.2 ``:52030``, 4.3.0 ``:59044``), so the
    caller appends it right after the event's ``SHORT-NAME``. One ``DISABLED-MODE-IREF`` per mode, in model order,
    holding the ``R-MODE-IN-ATOMIC-SWC-INSTANCE-REF`` group's three references in its order (4.2.2 ``:51822``, 4.3.0
    ``:58836``): ``CONTEXT-PORT-REF`` to the component's own ``R-PORT-PROTOTYPE``, then the two mode references
    **verbatim** (SWCraft models no mode-switch interface).
    """
    if not event.disabled_modes:
        return None
    irefs = sub_element(node, "DISABLED-MODE-IREFS")
    for mode in event.disabled_modes:
        iref = sub_element(irefs, "DISABLED-MODE-IREF")
        reference_element(
            iref,
            "CONTEXT-PORT-REF",
            f"{placed_path(HOME_PACKAGE.COMPONENT_TYPES, swc.name, layer=SWC_LAYER)}/{mode.port}",
            dest="R-PORT-PROTOTYPE",
        )
        reference_element(
            iref,
            "CONTEXT-MODE-DECLARATION-GROUP-PROTOTYPE-REF",
            mode.mode_group_ref,
            dest="MODE-DECLARATION-GROUP-PROTOTYPE",
        )
        reference_element(iref, "TARGET-MODE-DECLARATION-REF", mode.mode_ref, dest="MODE-DECLARATION")
    return irefs


#: One resolved access point, in emission order: the container tag, the derived
#: ``SHORT-NAME``, the port it goes through, that port's interface, the
#: interface member it names and the entry's own ``uuid``.
_AccessPoint = tuple[str, str, Any, Interface, str, str | None]


def _interface_member_names(iface: Interface) -> frozenset[str]:
    """Return every member name *iface* declares: data elements or operations.

    The two attributes are read by name rather than through ``getattr``, for the
    reason ``validator.access_entries`` states: the coverage oracle binds a
    field read to the attribute it names and abstains on a name it cannot narrow.
    """
    if isinstance(iface, SRInterface):
        return frozenset(element.name for element in iface.data_elements)
    if isinstance(iface, CSInterface):
        return frozenset(operation.name for operation in iface.operations)
    # An external interface stub's members are asked through
    # `validator.stub_member_names` before this is reached; this arm fails closed.
    return frozenset()


def _access_point_plan(
    swc: SWComponent,
    runnable: Runnable,
    port_interfaces: dict[str, tuple[Any, Interface]],
) -> list[_AccessPoint]:
    """Resolve *runnable*'s three access lists into the points to emit, or raise.

    Each refusal is one of the ``rule:swc.access.*`` findings; every offender of one runnable is batched into one
    ``ValueError``.

    Each point takes its entry's stated ``name``, else :func:`access_point_name`'s derived form.

    Returns:
        Every point to emit, in the schema's container order (:data:`ACCESS_CONTAINER_ORDER`), then each list's
        declaration order; empty when the runnable declares none.

    Raises:
        ValueError: if an entry names a port the component does not declare, a port of the wrong interface kind or
            the wrong direction, or a member the port's interface (or stub list) does not declare; or if two
            unstated entries of one runnable derive one ``SHORT-NAME``.
    """

    # `(list name, container tag, port, member field, member, stated name, uuid)`
    # for every entry, the lists read as named attributes for the coverage oracle.
    entries: list[tuple[str, str, str, str, str, str | None, str | None]] = []
    # The form picks the container: an implicit read is a `dataReadAccess` in
    # `DATA-READ-ACCESSS`, an implicit write a `dataWriteAccess` in
    # `DATA-WRITE-ACCESSS`; the element is the same `VARIABLE-ACCESS`.
    for read in runnable.reads:
        container = READ_CONTAINERS[read.by]
        entries.append(("reads", container, read.port, "element", read.element, read.name, read.uuid))
    for write in runnable.writes:
        container = "DATA-WRITE-ACCESSS" if write.by == "implicit" else "DATA-SEND-POINTS"
        entries.append(("writes", container, write.port, "element", write.element, write.name, write.uuid))
    for call in runnable.calls:
        entries.append(("calls", "SERVER-CALL-POINTS", call.port, "operation", call.operation, call.name, call.uuid))
    if not entries:
        return []

    planned: list[_AccessPoint] = []
    refusals: list[str] = []
    for list_name, container, port_name, member_field, member, stated, uuid in entries:
        needed_kind, needed_direction = ACCESS_LIST_NEEDS[list_name]
        subject = f"runnable {runnable.name!r} {list_name} entry {port_name!r}.{member!r}"
        resolved = port_interfaces.get(port_name)
        if resolved is None:
            refusals.append(f"{subject} names port {port_name!r}, which the component does not declare")
            continue
        port, iface = resolved
        # The kind across an external interface stub is never compared. The
        # entry resolves against the stub's own member list, as
        # `check_runnable_access` does: an unlisted member is refused before the
        # direction, so each entry gets one refusal.
        if isinstance(iface, ExternalInterface):
            members = stub_member_names(iface, member_field)
            if member not in members:
                rule = "swc.access.unknown-operation" if member_field == "operation" else "swc.access.unknown-element"
                refusals.append(
                    f"{subject} goes through port {port_name!r}, but "
                    f"{stub_member_miss(iface, member_field, member)} ({rule})"
                )
                continue
        elif iface.kind != needed_kind:
            refusals.append(
                f"{subject} goes through port {port_name!r}, whose interface {iface.name!r} is "
                f"{INTERFACE_KIND_PROSE[iface.kind]}; `{list_name}` needs a "
                f"{INTERFACE_KIND_PROSE[needed_kind]} port"
            )
            continue
        else:
            members = _interface_member_names(iface)
        if port.direction != needed_direction:
            refusals.append(
                f"{subject} goes through port {port_name!r}, which is a {port.direction} port; "
                f"`{list_name}` needs a {needed_direction} port"
            )
            continue
        if member not in members:
            refusals.append(
                f"{subject} names {member_field} {member!r} of port {port_name!r}, which interface "
                f"{iface.name!r} does not declare"
            )
            continue
        derived = access_point_name(ACCESS_LIST_PREFIXES[list_name], port_name, member)
        planned.append((container, derived if stated is None else stated, port, iface, member, uuid))

    if refusals:
        raise ValueError(
            f"SWC {swc.name!r} declares runnable access entries that do not resolve: "
            f"{'; '.join(refusals)}. `swcraft check-model` reports the same offenders under "
            "the `swc.access.*` rules."
        )

    # A stated name sharing a SHORT-NAME is `_check_access_point_names`'
    # refusal; this one names the derived collision, and the runnable's
    # `ShortNameScope` in `_emit_access_points` is the backstop behind both.
    owners: dict[str, list[str]] = {}
    for (_container, name, port, _iface, member, _uuid), (list_name, *_rest, stated, _entry_uuid) in zip(
        planned, entries, strict=True
    ):
        if stated is None:
            owners.setdefault(name, []).append(
                f"{list_name} port {port.name!r} {'operation' if list_name == 'calls' else 'element'} {member!r}"
            )
    shared = [
        f"{name!r} is derived from " + " and ".join(claimants)
        for name, claimants in sorted(owners.items())
        if len(claimants) > 1
    ]
    if shared:
        raise ValueError(
            f"Two or more access entries of SWC {swc.name!r} runnable {runnable.name!r} derive one "
            f"access point SHORT-NAME: {'; '.join(shared)}. A port name and a member name may both "
            "contain '_', so the derivation is not injective; rename one of the conflicting names."
        )

    order = {tag: rank for rank, tag in enumerate(ACCESS_CONTAINER_ORDER)}
    return sorted(planned, key=lambda point: order[point[0]])


def _emit_variable_access(
    container: etree._Element,
    name: str,
    swc: SWComponent,
    port: Any,
    iface: Interface,
    element: str,
) -> etree._Element:
    """Emit one ``VARIABLE-ACCESS``, a read or a write.

    The element is identical in every data container; the container says which
    access it is, and the port's direction moves the ``DEST``. Its shape is the
    minimal one the schema admits: ``SHORT-NAME`` then
    ``ACCESSED-VARIABLE/AUTOSAR-VARIABLE-IREF`` holding exactly the two
    references, with no ``SCOPE`` and no ``ROOT-``/``CONTEXT-DATA-PROTOTYPE-REF``.
    The paths are the port's own and the one :func:`_emit_com_specs` writes, so
    ``arxml_import/swc_mapping.py``'s exact-path resolution reads the output back.
    """
    node = named_element(container, "VARIABLE-ACCESS", name)
    iref = sub_element(sub_element(node, "ACCESSED-VARIABLE"), "AUTOSAR-VARIABLE-IREF")
    reference_element(
        iref,
        "PORT-PROTOTYPE-REF",
        f"{placed_path(HOME_PACKAGE.COMPONENT_TYPES, swc.name, layer=SWC_LAYER)}/{port.name}",
        dest="P-PORT-PROTOTYPE" if port.direction == "provide" else "R-PORT-PROTOTYPE",
    )
    reference_element(
        iref,
        "TARGET-DATA-PROTOTYPE-REF",
        _member_path(iface, element),
        dest="VARIABLE-DATA-PROTOTYPE",
    )
    return node


def _emit_server_call_point(
    container: etree._Element,
    name: str,
    swc: SWComponent,
    port: Any,
    iface: Interface,
    call: OperationCallRef,
) -> etree._Element:
    """Emit one ``SYNCHRONOUS-`` or ``ASYNCHRONOUS-SERVER-CALL-POINT``.

    The synchronous point is written in one shape: ``SHORT-NAME``,
    ``OPERATION-IREF`` holding the port and the operation, and ``TIMEOUT``
    :data:`CALL_POINT_TIMEOUT`. ``CALLED-FROM-WITHIN-EXCLUSIVE-AREA-REF`` is
    not written.

    **An asynchronous call** is the sibling element with the same
    ``OPERATION-IREF`` (``group SERVER-CALL-POINT`` holds it and ``TIMEOUT`` for
    both, ``group ASYNCHRONOUS-SERVER-CALL-POINT`` is an empty sequence, one
    order at 4.2.2 and 4.3.0), with ``TIMEOUT`` **only when the call states**
    ``timeout``, written exactly through ``format_float``. Never an invented
    ``0``: ``TIMEOUT``
    is ``minOccurs="0"`` in both XSDs (4-2-2.xsd ``:56707``, 4-3-0.xsd
    ``:65456``), so an absent one is valid at both versions and partial under
    ``[TPS_GST_00057]``, and **not complete** against the meta-model's
    multiplicity 1 -- what the source export states, and no entry of the
    input-vs-output oracle's allowed differences.
    """
    asynchronous = call.asynchronous
    node = named_element(
        container,
        "ASYNCHRONOUS-SERVER-CALL-POINT" if asynchronous else "SYNCHRONOUS-SERVER-CALL-POINT",
        name,
        call.uuid,
    )
    iref = sub_element(node, "OPERATION-IREF")
    reference_element(
        iref,
        "CONTEXT-R-PORT-REF",
        f"{placed_path(HOME_PACKAGE.COMPONENT_TYPES, swc.name, layer=SWC_LAYER)}/{port.name}",
        dest="R-PORT-PROTOTYPE",
    )
    reference_element(
        iref,
        "TARGET-REQUIRED-OPERATION-REF",
        _member_path(iface, call.operation),
        dest="CLIENT-SERVER-OPERATION",
    )
    if not asynchronous:
        sub_element(node, "TIMEOUT", CALL_POINT_TIMEOUT)
    elif call.timeout is not None:
        sub_element(node, "TIMEOUT", format_float(call.timeout))
    return node


@dataclass(frozen=True, kw_only=True)
class _RunnableNode:
    """One runnable being emitted: its ``RUNNABLE-ENTITY``, its component, the runnable and its name space.

    Attributes:
        node: the runnable's ``RUNNABLE-ENTITY``.
        swc: the component declaring it.
        runnable: the runnable.
        scope: the ``SHORT-NAME`` scope on *node* that its access and result points claim together.
    """

    node: etree._Element
    swc: SWComponent
    runnable: Runnable
    scope: ShortNameScope


def _emit_access_points(
    at: _RunnableNode,
    port_interfaces: dict[str, tuple[Any, Interface]],
    local_reads: list[tuple[str, str, str | None]],
) -> None:
    """Emit *at.runnable*'s access containers into its ``RUNNABLE-ENTITY`` (*at.node*).

    Called between ``CAN-BE-INVOKED-CONCURRENTLY`` and ``SYMBOL``, where both
    licensed schemas put the containers. Each container is created on its first
    entry and in the schema's order, so a runnable that declares no list emits
    none.

    **The ``SHORT-NAME`` scope is the runnable, not a container**: the container
    carries no path segment, so all containers share one name space. *at.scope* is
    built on the ``RUNNABLE-ENTITY`` by :func:`_emit_runnables`, so the ``RV_`` /
    ``WV_`` names and the port access names claim it together; it is the
    structural backstop behind :func:`_access_point_plan` and
    :func:`naming._check_access_point_names`.

    The runnable's ``READ-LOCAL-VARIABLES`` (*local_reads*) is written here too,
    because the schema puts it between the port containers and
    ``SERVER-CALL-POINTS`` (``group RUNNABLE-ENTITY``, one order at 4.2.2 and
    4.3.0).
    """
    node, swc, runnable, scope = at.node, at.swc, at.runnable, at.scope
    planned = _access_point_plan(swc, runnable, port_interfaces)
    # The plan is in the schema's container order, the call points last: the port
    # containers, then `READ-LOCAL-VARIABLES`, then `SERVER-CALL-POINTS`.
    port_points = [entry for entry in planned if entry[0] != "SERVER-CALL-POINTS"]
    call_points = [entry for entry in planned if entry[0] == "SERVER-CALL-POINTS"]
    containers: dict[str, etree._Element] = {}
    for container_tag, name, port, iface, member, uuid in port_points:
        scope.claim(name)
        container = containers.get(container_tag)
        if container is None:
            container = sub_element(node, container_tag)
            containers[container_tag] = container
        set_uuid(_emit_variable_access(container, name, swc, port, iface, member), uuid)
    _emit_local_variable_accesses(node, "READ-LOCAL-VARIABLES", swc, local_reads, scope)
    if call_points:
        # One runnable holds one `(port, operation)` pair once (refused at load),
        # so the pair finds the call whose synchrony and timeout the point takes.
        calls = {(call.port, call.operation): call for call in runnable.calls}
        container = sub_element(node, "SERVER-CALL-POINTS")
        for _tag, name, port, iface, member, _uuid in call_points:
            scope.claim(name)
            _emit_server_call_point(container, name, swc, port, iface, calls[(port.name, member)])


def _local_access_plan(
    swc: SWComponent, runnable: Runnable
) -> tuple[list[tuple[str, str, str | None]], list[tuple[str, str, str | None]]]:
    """Return *runnable*'s variable accesses as ``(SHORT-NAME, variable, uuid)``, reads and writes apart.

    Each entry takes its stated ``name``, else ``RV_{variable}`` /
    ``WV_{variable}`` (``validator.emitted_variable_access_names`` is the same
    rule), in each list's own order. Each list is read by its own attribute,
    not through ``validator.variable_access_entries``, so the coverage oracle
    sees this module read ``variable_read.variable`` and ``variable_write.variable``.

    Raises:
        ValueError: on an entry naming no variable of *swc*, a backstop for
            :func:`model_checks.check_inter_runnable_variables`
            (``rule:swc.variable-access.unknown-variable``; ``[constr_2026]``:
            the variable is owned by the runnable's own behaviour).
    """
    declared = {variable.name for variable in swc.variables}
    planned: dict[str, list[tuple[str, str, str | None]]] = {"reads_variables": [], "writes_variables": []}
    entries = [
        *(("reads_variables", read.variable, read.name, read.uuid) for read in runnable.reads_variables),
        *(("writes_variables", write.variable, write.name, write.uuid) for write in runnable.writes_variables),
    ]
    for list_name, variable, stated, uuid in entries:
        if variable not in declared:
            raise ValueError(
                f"SWC {swc.name!r} runnable {runnable.name!r} {list_name} entry names variable {variable!r}, "
                "which the component does not declare (rule:swc.variable-access.unknown-variable)"
            )
        derived = f"{VARIABLE_ACCESS_LIST_PREFIXES[list_name]}{variable}"
        planned[list_name].append((derived if stated is None else stated, variable, uuid))
    return planned["reads_variables"], planned["writes_variables"]


def _emit_local_variable_accesses(
    node: etree._Element,
    tag: str,
    swc: SWComponent,
    planned: list[tuple[str, str, str | None]],
    scope: ShortNameScope,
) -> None:
    """Emit ``READ-LOCAL-VARIABLES`` or ``WRITTEN-LOCAL-VARIABLES`` into a runnable, or nothing.

    One ``VARIABLE-ACCESS`` per entry, in *planned*'s order: ``SHORT-NAME``,
    then ``ACCESSED-VARIABLE`` holding one ``LOCAL-VARIABLE-REF``
    ``DEST="VARIABLE-DATA-PROTOTYPE"`` -- the form ``[TPS_SWCT_01521]`` requires
    for both roles -- naming the variable
    :func:`_emit_inter_runnable_variables` writes in the same behaviour
    (``[constr_2026]``). **No ``SCOPE`` is written**: the model has no field for
    it, and the element is optional at both versions. Each name is claimed in
    *scope*, the runnable's one name space.
    """
    if not planned:
        return
    container = sub_element(node, tag)
    behaviour_path = f"{placed_path(HOME_PACKAGE.COMPONENT_TYPES, swc.name, layer=SWC_LAYER)}/{_behavior_name(swc)}"
    for name, variable, uuid in planned:
        scope.claim(name)
        access = named_element(container, "VARIABLE-ACCESS", name, uuid)
        reference_element(
            sub_element(access, "ACCESSED-VARIABLE"),
            "LOCAL-VARIABLE-REF",
            f"{behaviour_path}/{variable}",
            dest="VARIABLE-DATA-PROTOTYPE",
        )


def _has_access_points(swc: SWComponent) -> bool:
    """Return whether any runnable of *swc* declares at least one access entry."""
    return any(runnable.reads or runnable.writes or runnable.calls for runnable in swc.runnables)


def emit_marker(behavior: etree._Element, marker: Marker) -> None:
    """Add *marker*'s ``SD`` to *behavior*'s ``SWCRAFT`` group, opening the group when absent.

    The ``SD`` joins the group after every ``SD`` in it. The group's ``ADMIN-DATA`` sits immediately after the
    behaviour's ``SHORT-NAME`` (valid there at 4.2.2 and 4.3.0, refused after ``EVENTS``).
    """
    datum = sub_element(_swcraft_marker_group(behavior), "SD", marker.text)
    datum.set("GID", marker.sd_gid)


def _emit_data_type_mapping_refs(
    behavior: etree._Element,
    swc: SWComponent,
    mapping_set_names: frozenset[str],
) -> etree._Element | None:
    """Emit ``DATA-TYPE-MAPPING-REFS`` for the sets *swc* names, or nothing.

    Every name is resolved **before** the container is created, so an undeclared
    set leaves no half-written block behind. The order is the component's
    declaration order, not sorted: ``import model`` reads it back in source
    order, so a sorted one would not round-trip.

    Returns:
        The created ``DATA-TYPE-MAPPING-REFS``, or None when the component names
        no set.

    Raises:
        ValueError: naming every entry that resolves to no declared set;
            ``check-model`` reports the same model one issue at a time under
            ``rule:swc.unknown-mapping-set``.
    """
    if not swc.data_type_mappings:
        return None
    unknown = [name for name in swc.data_type_mappings if name not in mapping_set_names]
    if unknown:
        raise ValueError(
            f"SWC '{swc.name}' names mapping set(s) {sorted(set(unknown))}, which are not declared in "
            "data_types/mapping_sets/ ('swcraft check-model' reports the same model)."
        )
    refs = sub_element(behavior, "DATA-TYPE-MAPPING-REFS")
    for name in swc.data_type_mappings:
        reference_element(
            refs,
            "DATA-TYPE-MAPPING-REF",
            placed_path(HOME_PACKAGE.MAPPING_SETS, name),
            dest="DATA-TYPE-MAPPING-SET",
        )
    return refs


def _swcraft_marker_group(behavior: etree._Element) -> etree._Element:
    """Return *behavior*'s ``<SDG GID="SWCRAFT">``, found where it stands and created only where it is missing.

    Each of the three levels is looked up before anything is created: ``ADMIN-DATA``
    goes immediately after the behaviour's ``SHORT-NAME`` (the position the schema
    admits for an ``IDENTIFIABLE``'s ``ADMIN-DATA``) and holds at most one ``SDGS``,
    so every capability marker shares one ``ADMIN-DATA``, ``SDGS`` and
    ``SWCRAFT`` group whichever runs first.
    """
    admin = next((child for child in behavior if etree.QName(child).localname == "ADMIN-DATA"), None)
    if admin is None:
        admin = sub_element(behavior, "ADMIN-DATA")
        behavior.insert(1, admin)  # moved from the end to the place after SHORT-NAME
    groups = next((child for child in admin if etree.QName(child).localname == "SDGS"), None)
    if groups is None:
        groups = sub_element(admin, "SDGS")
    group = next(
        (child for child in groups if etree.QName(child).localname == "SDG" and child.get("GID") == SDG_GID),
        None,
    )
    if group is None:
        group = sub_element(groups, "SDG")
        group.set("GID", SDG_GID)
    return group


def _emit_runnables(
    behavior: etree._Element,
    swc: SWComponent,
    port_interfaces: dict[str, tuple[Any, Interface]],
    behavior_path: str,
) -> etree._Element | None:
    """Emit ``RUNNABLES``, or nothing for a runnable-less component.

    ``MINIMUM-START-INTERVAL`` is written exactly, through ``format_float``.
    ``SYMBOL`` is the runnable's ``symbol`` when stated and its name otherwise:
    ``RunnableEntity.symbol`` is the ``CIdentifier`` naming the entry point,
    multiplicity 1 (Table 7.3 of SWCT R4.2.2, Table 7.4 of R4.3.0), and
    ``SYMBOL`` is ``AR:C-IDENTIFIER`` in ``group RUNNABLE-ENTITY`` (XSD 4.2.2
    ``:54774``, 4.3.0 ``:62730``); :func:`model_checks.check_runnable_symbols` has refused a
    stated one that is not a C identifier or that two runnables share.

    Child order, one order at 4.2.2 and 4.3.0: ``group EXECUTABLE-ENTITY``
    orders ``CAN-ENTER-…``, ``EXCLUSIVE-AREA-NESTING-ORDER-REFS``,
    ``MINIMUM-START-INTERVAL``, ``REENTRANCY-LEVEL``, ``RUNS-INSIDE-…`` and
    precedes ``group RUNNABLE-ENTITY``; then the result points
    (:func:`_emit_result_points`), ``CAN-BE-INVOKED-CONCURRENTLY``, the access
    containers (:func:`_emit_access_points`, resolved against
    *port_interfaces*), ``SYMBOL`` and ``WRITTEN-LOCAL-VARIABLES``.
    *behavior_path* is the path every reference is written under.
    """
    if not swc.runnables:
        return None
    runnables = sub_element(behavior, "RUNNABLES")
    scope = ShortNameScope(runnables, f"RUNNABLES of SWC {swc.name!r}")
    for runnable in swc.runnables:
        node = scope.create("RUNNABLE-ENTITY", runnable.name, runnable.uuid)
        set_description(node, runnable.description)
        can_enter, runs_inside = _exclusive_area_plan(swc, runnable)
        _emit_exclusive_area_refs(node, _CAN_ENTER_EXCLUSIVE_AREA_ROLE, can_enter, behavior_path)
        sub_element(node, "MINIMUM-START-INTERVAL", format_float(runnable.min_start_interval))
        _emit_exclusive_area_refs(node, _RUNS_INSIDE_EXCLUSIVE_AREA_ROLE, runs_inside, behavior_path)
        # One name space for the port access points, the variable accesses and
        # the result points, built once before every emitter.
        access_scope = ShortNameScope(node, f"RUNNABLE-ENTITY {runnable.name!r} of SWC {swc.name!r}")
        _emit_result_points(node, swc, runnable, behavior_path, access_scope)
        sub_element(node, "CAN-BE-INVOKED-CONCURRENTLY", runnable.concurrent)
        local_reads, local_writes = _local_access_plan(swc, runnable)
        _emit_access_points(
            _RunnableNode(node=node, swc=swc, runnable=runnable, scope=access_scope), port_interfaces, local_reads
        )
        sub_element(node, "SYMBOL", runnable.symbol if runnable.symbol is not None else runnable.name)
        # The schema puts `WRITTEN-LOCAL-VARIABLES` after `SYMBOL` and `WAIT-POINTS`.
        _emit_local_variable_accesses(node, "WRITTEN-LOCAL-VARIABLES", swc, local_writes, access_scope)
    return runnables


def _call_point_name(call: OperationCallRef) -> str:
    """Return the ``SHORT-NAME`` of *call*'s call point: its stated ``name``, else ``Call_{port}_{operation}``.

    :func:`_access_point_plan`'s rule for a ``calls`` entry, for a result point's
    reference.
    """
    if call.name is not None:
        return call.name
    return access_point_name(ACCESS_LIST_PREFIXES["calls"], call.port, call.operation)


def _result_point_plan(swc: SWComponent, runnable: Runnable, behavior_path: str) -> list[tuple[str, str]]:
    """Return *runnable*'s result points as ``(SHORT-NAME, the call point's path)``, polls first.

    One per ``poll: true`` call, in ``calls`` order, referencing the runnable's
    **own** call point (a poll: the calling runnable fetches the result itself,
    ``[constr_2006]``); then one per ``call_returned`` event, in event order,
    referencing the component's one asynchronous call point of the event's pair,
    on whichever runnable makes the call (``[TPS_SWCT_01346]``'s example). The
    order is ``validator.result_point_entries``'.

    Raises:
        ValueError: on an event whose pair is not called asynchronously by
            exactly one runnable of *swc*, a backstop for
            :func:`document._check_access_forms`.
    """
    planned: list[tuple[str, str]] = []
    for call in runnable.calls:
        if call.poll:
            planned.append(
                (
                    result_point_name(call.port, call.operation, call.result),
                    f"{behavior_path}/{runnable.name}/{_call_point_name(call)}",
                )
            )
    for event in runnable.events:
        if not isinstance(event, CallReturnedEvent):
            continue
        callers = [
            (caller, call)
            for caller in swc.runnables
            for call in caller.calls
            if call.asynchronous and (call.port, call.operation) == (event.port, event.operation)
        ]
        if len(callers) != 1:
            raise ValueError(
                f"SWC {swc.name!r} runnable {runnable.name!r} has a call_returned event naming "
                f"{event.port!r}.{event.operation!r}, which {len(callers)} runnables of the component call "
                "asynchronously; its result point references exactly one call point "
                "(rule:swc.call-returned-event.unknown-call / ambiguous-call)"
            )
        ((caller, call),) = callers
        planned.append(
            (
                result_point_name(event.port, event.operation, event.result),
                f"{behavior_path}/{caller.name}/{_call_point_name(call)}",
            )
        )
    return planned


def _emit_result_points(
    node: etree._Element,
    swc: SWComponent,
    runnable: Runnable,
    behavior_path: str,
    scope: ShortNameScope,
) -> None:
    """Emit *runnable*'s ``ASYNCHRONOUS-SERVER-CALL-RESULT-POINTS``, or nothing.

    One ``ASYNCHRONOUS-SERVER-CALL-RESULT-POINT`` per :func:`_result_point_plan`
    entry: ``SHORT-NAME``, then ``ASYNCHRONOUS-SERVER-CALL-POINT-REF``
    ``DEST="ASYNCHRONOUS-SERVER-CALL-POINT"`` (the one value of its subtypes enum)
    -- the element's order at 4.2.2 and 4.3.0, where 4.3.0's
    ``ABSTRACT-ACCESS-POINT`` group adds no element. No ``VARIATION-POINT``: the
    model has no field for it. Each name is claimed in *scope*.
    """
    planned = _result_point_plan(swc, runnable, behavior_path)
    if not planned:
        return
    wrapper = sub_element(node, "ASYNCHRONOUS-SERVER-CALL-RESULT-POINTS")
    for name, call_point_path in planned:
        scope.claim(name)
        point = named_element(wrapper, "ASYNCHRONOUS-SERVER-CALL-RESULT-POINT", name)
        reference_element(
            point, "ASYNCHRONOUS-SERVER-CALL-POINT-REF", call_point_path, dest="ASYNCHRONOUS-SERVER-CALL-POINT"
        )


#: The ``(wrapper, reference)`` tags each of a runnable's two exclusive area lists
#: is written as: the roles ``canEnterExclusiveArea`` and
#: ``runsInsideExclusiveArea`` of ``ExecutableEntity`` (``[TPS_SWCT_01049]``).
_CAN_ENTER_EXCLUSIVE_AREA_ROLE: tuple[str, str] = ("CAN-ENTER-EXCLUSIVE-AREA-REFS", "CAN-ENTER-EXCLUSIVE-AREA-REF")
_RUNS_INSIDE_EXCLUSIVE_AREA_ROLE: tuple[str, str] = (
    "RUNS-INSIDE-EXCLUSIVE-AREA-REFS",
    "RUNS-INSIDE-EXCLUSIVE-AREA-REF",
)


def _exclusive_area_plan(swc: SWComponent, runnable: Runnable) -> tuple[list[str], list[str]]:
    """Return the areas *runnable* names, ``can_enter`` and ``runs_inside`` apart, in declared order.

    Each list is read by its own attribute for the coverage oracle
    (:func:`_local_access_plan`'s reason).

    Raises:
        ValueError: on an entry naming no area of *swc*, a backstop for
            :func:`model_checks.check_exclusive_areas` (the InternalBehavior's
            ``exclusiveArea`` *is local to the component*, its class table in
            both TPS editions).
    """
    declared = {area.name for area in swc.exclusive_areas}
    can_enter = [entry.area for entry in runnable.can_enter]
    runs_inside = [entry.area for entry in runnable.runs_inside]
    for list_name, areas in (("can_enter", can_enter), ("runs_inside", runs_inside)):
        for area in areas:
            if area not in declared:
                raise ValueError(
                    f"SWC {swc.name!r} runnable {runnable.name!r} {list_name} entry names exclusive area {area!r}, "
                    "which the component does not declare (rule:swc.exclusive-area.unknown-area)"
                )
    return can_enter, runs_inside


def _emit_exclusive_area_refs(
    node: etree._Element,
    role: tuple[str, str],
    areas: list[str],
    behavior_path: str,
) -> None:
    """Emit one runnable's ``CAN-ENTER-…`` or ``RUNS-INSIDE-EXCLUSIVE-AREA-REFS``, or nothing.

    One reference per entry, in *areas*' order, each ``DEST="EXCLUSIVE-AREA"``
    (``EXCLUSIVE-AREA--SUBTYPES-ENUM``'s one value at both versions) naming
    ``{behavior_path}/{area}``, the area :func:`_emit_exclusive_areas` writes in
    the same behaviour. An empty list writes no wrapper.
    """
    if not areas:
        return
    wrapper_tag, reference_tag = role
    wrapper = sub_element(node, wrapper_tag)
    for area in areas:
        reference_element(wrapper, reference_tag, f"{behavior_path}/{area}", dest="EXCLUSIVE-AREA")


def _emit_exclusive_areas(behavior: etree._Element, swc: SWComponent) -> None:
    """Emit the component's ``EXCLUSIVE-AREAS`` into *behavior*, or nothing.

    One ``EXCLUSIVE-AREA`` per declared area, in declared order, holding its ``SHORT-NAME`` and, when the
    description is non-empty, its ``DESC`` -- the class has no attribute of its own (``ExclusiveArea``'s table,
    ``[TPS_SWCT_01031]``). No ``VARIATION-POINT``, no ``EXCLUSIVE-AREA-NESTING-ORDERS`` and (4.3.0) no
    ``EXCLUSIVE-AREA-POLICYS`` is written: the model has no field for them, and their absence is the standard's
    default (``apiPrinciple`` *common*; the nesting orders *the default scenario*, ``[TPS_SWCT_01459]``). A
    collision across the behaviour's containers is :func:`document._check_name_space_collisions`' refusal.
    """
    if not swc.exclusive_areas:
        return
    wrapper = sub_element(behavior, "EXCLUSIVE-AREAS")
    scope = ShortNameScope(wrapper, f"EXCLUSIVE-AREAS of SWC {swc.name!r}")
    for area in swc.exclusive_areas:
        node = scope.create("EXCLUSIVE-AREA", area.name, area.uuid)
        set_description(node, area.description)


def _emit_handle_termination_and_restart(behavior: etree._Element, swc: SWComponent) -> None:
    """Emit ``HANDLE-TERMINATION-AND-RESTART`` when the model sets it.

    The position is the schema's: after ``EVENTS`` and ``EXPLICIT-INTER-RUNNABLE-VARIABLES``, before
    ``IMPLICIT-INTER-RUNNABLE-VARIABLES``, ``PORT-API-OPTIONS`` (``AUTOSAR_4-2-2.xsd:60954``,
    ``AUTOSAR_4-3-0.xsd:70249``; not emitted) and ``RUNNABLES``. A component that sets nothing gets **no** element,
    never a synthesized ``NO-SUPPORT``; :func:`document._check_termination_and_restart` refuses that model later.
    """
    if swc.handle_termination_and_restart is None:
        return
    sub_element(
        behavior,
        "HANDLE-TERMINATION-AND-RESTART",
        HANDLE_TERMINATION_AND_RESTART_LITERALS[swc.handle_termination_and_restart],
    )


#: The ``SWC-INTERNAL-BEHAVIOR`` wrapper each value of a variable's ``access``
#: is written in: the roles
#: ``explicitInterRunnableVariable`` and ``implicitInterRunnableVariable`` of
#: ``[TPS_SWCT_01052]``.
_VARIABLE_WRAPPERS: dict[str, str] = {
    "explicit": "EXPLICIT-INTER-RUNNABLE-VARIABLES",
    "implicit": "IMPLICIT-INTER-RUNNABLE-VARIABLES",
}


def _emit_inter_runnable_variables(
    behavior: etree._Element,
    swc: SWComponent,
    access: str,
    scope: ShortNameScope,
    type_registry: DataDescription | None,
) -> None:
    """Emit the variables of one role into *behavior*, or nothing.

    The wrapper is :data:`_VARIABLE_WRAPPERS`' for *access*, the variables in declaration order. Each
    ``VARIABLE-DATA-PROTOTYPE`` holds, in the schema's order:

    * ``SHORT-NAME``, and ``DESC`` when the ``description`` is non-empty;
    * ``SW-DATA-DEF-PROPS`` with ``SW-CALIBRATION-ACCESS`` when one is stated. No ``SW-IMPL-POLICY``: the model has
      none, and ``standard``, the standard's default, is the only value ``[constr_2038]`` / ``[constr_2039]`` admit;
    * ``TYPE-TREF`` with the ``DEST`` of the resolved type;
    * ``INIT-VALUE`` with the ``init`` **in place** (``[TPS_SWCT_01637]``), never a new ``CONSTANT-SPECIFICATION``.

    *scope* is the behaviour's one name space for the variables of both roles.
    """
    variables = [variable for variable in swc.variables if variable.access == access]
    if not variables:
        return
    if type_registry is None:
        # A backstop, never an assert (`python -O` strips one): `_emit_swc` refuses a
        # component with variables and no declared types before anything is emitted.
        raise ValueError(f"SWC {swc.name!r} declares inter-runnable variables, and the model declares no data type")
    wrapper = sub_element(behavior, _VARIABLE_WRAPPERS[access])
    for variable in variables:
        scope.claim(variable.name)
        prototype = named_element(wrapper, "VARIABLE-DATA-PROTOTYPE", variable.name, variable.uuid)
        set_description(prototype, variable.description)
        emit_sw_data_def_props(prototype, variable.sw_calibration_access)
        variable_type, application = prototype_type(variable)
        if variable_type is None:
            # A backstop: `rule:swc.variable.type-form` refuses a variable with neither field at load.
            raise ValueError(f"SWC {swc.name!r} variable {variable.name!r} states no type")
        emit_type_reference(prototype, "TYPE-TREF", variable_type, type_registry, application=application)
        if variable.init is not None:
            emit_value_specification(
                sub_element(prototype, "INIT-VALUE"),
                variable.init,
                variable_type,
                type_registry,
                application=application,
                own=True,
            )


def _behavior_name(swc: SWComponent) -> str:
    """Return the ``SHORT-NAME`` *swc*'s ``SWC-INTERNAL-BEHAVIOR`` is written with.

    The stated ``behavior_name``, else ``{swc}_InternalBehavior``
    (``validator.emitted_behavior_name``'s rule). Every path to the behaviour
    asks it, so all follow a stated name together.
    """
    return f"{swc.name}{INTERNAL_BEHAVIOR_SUFFIX}" if swc.behavior_name is None else swc.behavior_name


def _emit_internal_behavior(
    swc_node: etree._Element,
    swc: SWComponent,
    port_interfaces: dict[str, tuple[Any, Interface]],
    mapping_set_names: frozenset[str],
    type_registry: DataDescription | None,
) -> etree._Element:
    """Emit the component's ``SWC-INTERNAL-BEHAVIOR`` nested inside *swc_node*.

    Every optional container is omitted when empty. The children, in the schema's order (one at 4.2.2 and 4.3.0):
    the capability marker (only when a runnable declares an access entry), ``DATA-TYPE-MAPPING-REFS``,
    ``EXCLUSIVE-AREAS``, ``EVENTS``, ``EXPLICIT-INTER-RUNNABLE-VARIABLES``, ``HANDLE-TERMINATION-AND-RESTART``,
    ``IMPLICIT-INTER-RUNNABLE-VARIABLES``, ``RUNNABLES``, and always last ``SUPPORTS-MULTIPLE-INSTANTIATION``.

    No ``PORT-API-OPTIONS`` is written. The model states no port API option, ``SwcInternalBehavior.portAPIOption``
    is ``0..*`` (SWCT R4.2.2 ``:23196``, R4.3.0 ``:25726``) and the container ``minOccurs="0"``
    (``AUTOSAR_4-2-2.xsd:61042``, ``AUTOSAR_4-3-0.xsd:70337``), and the RTE acts on a flag set to true only
    (``[SWS_Rte_02613]``, ``[SWS_Rte_03799]``, ``[SWS_Rte_07100]``, SWS RTE R22-11), so no option and an option with
    both features off have one effect.

    Raises:
        ValueError: if ``data_type_mappings`` names a set the model does not declare
            (``rule:swc.unknown-mapping-set``).
    """
    behavior = named_element(sub_element(swc_node, "INTERNAL-BEHAVIORS"), "SWC-INTERNAL-BEHAVIOR", _behavior_name(swc))
    if _has_access_points(swc):
        emit_marker(behavior, ACCESS_POINTS)
    _emit_data_type_mapping_refs(behavior, swc, mapping_set_names)
    _emit_exclusive_areas(behavior, swc)
    behavior_path = f"{placed_path(HOME_PACKAGE.COMPONENT_TYPES, swc.name, layer=SWC_LAYER)}/{_behavior_name(swc)}"
    _emit_events(behavior, swc, behavior_path, port_interfaces)
    variable_scope = ShortNameScope(behavior, f"inter-runnable variables of SWC {swc.name!r}")
    _emit_inter_runnable_variables(behavior, swc, "explicit", variable_scope, type_registry)
    _emit_handle_termination_and_restart(behavior, swc)
    _emit_inter_runnable_variables(behavior, swc, "implicit", variable_scope, type_registry)
    _emit_runnables(behavior, swc, port_interfaces, behavior_path)
    sub_element(behavior, "SUPPORTS-MULTIPLE-INSTANTIATION", False)
    return behavior


def _emit_swc_implementation(package: ArxmlPackage, swc: SWComponent) -> etree._Element:
    """Emit the ``<swc>_Implementation`` package-level sibling.

    Emitted immediately after the component itself, not in a second pass at the
    end of the package. Its ``BEHAVIOR-REF`` follows a stated ``behavior_name``.
    """
    node = package.create_element("SWC-IMPLEMENTATION", f"{swc.name}{IMPLEMENTATION_SUFFIX}", layer=SWC_LAYER)
    reference_element(
        node,
        "BEHAVIOR-REF",
        f"{placed_path(HOME_PACKAGE.COMPONENT_TYPES, swc.name, layer=SWC_LAYER)}/{_behavior_name(swc)}",
        dest="SWC-INTERNAL-BEHAVIOR",
    )
    return node


def _emit_swc_timing(package: ArxmlPackage, swc: SWComponent) -> etree._Element | None:
    """Emit ``{swc}_Timing``, the component's execution-time budgets.

    One ``SWC-TIMING`` per component that :func:`emits_swc_timing`; ``None`` and nothing emitted otherwise. In the
    XSD's order (identical at 4.2.2 and 4.3.0): the ``SHORT-NAME``, one ``TIMING-REQUIREMENTS`` holding one
    ``EXECUTION-TIME-CONSTRAINT`` ``{runnable}_Budget`` per budgeted runnable in declared order, then
    ``BEHAVIOR-REF``. A constraint holds ``EXECUTABLE-REF`` to the runnable, ``EXECUTION-TIME-TYPE`` (``GROSS`` |
    ``NET``) and ``MAXIMUM`` as ``CSE-CODE`` -- the unit's code of TPS GST R4.3.0 Table 4.92 (R4.2.2
    ``[TPS_GST_00354]``) -- then ``CSE-CODE-FACTOR``, the integer as written: no conversion.

    **What it does not emit**: ``DESC``, ``TIMING-DESCRIPTIONS``, ``TIMING-GUARANTEES``, ``COMPONENT-REF``,
    ``COMPONENT-IREF``, ``MINIMUM``, ``TIMING-CONDITION-REF`` and ``VARIATION-POINT`` -- the model holds none of
    them -- and a task's ``wcet``, which no ``EXECUTABLE-ENTITY`` subtype can name.
    """
    if not emits_swc_timing(swc):
        return None
    budgeted = [runnable for runnable in swc.runnables if runnable.wcet is not None]
    node = package.create_element("SWC-TIMING", f"{swc.name}{TIMING_SUFFIX}", layer=SWC_LAYER)
    behavior_path = f"{placed_path(HOME_PACKAGE.COMPONENT_TYPES, swc.name, layer=SWC_LAYER)}/{_behavior_name(swc)}"
    requirements = sub_element(node, "TIMING-REQUIREMENTS")
    scope = ShortNameScope(requirements, f"TIMING-REQUIREMENTS of SWC-TIMING '{swc.name}{TIMING_SUFFIX}'")
    for runnable in budgeted:
        budget = parse_budget(runnable.wcet)
        constraint = scope.create("EXECUTION-TIME-CONSTRAINT", f"{runnable.name}{BUDGET_SUFFIX}")
        reference_element(constraint, "EXECUTABLE-REF", f"{behavior_path}/{runnable.name}", dest="RUNNABLE-ENTITY")
        # The pairing rule (`Runnable.wcet_type_is_paired`) makes a stated `wcet`
        # carry its `wcet_type`, so the type is read, never defaulted.
        sub_element(constraint, "EXECUTION-TIME-TYPE", str(runnable.wcet_type).upper())
        maximum = sub_element(constraint, "MAXIMUM")
        sub_element(maximum, "CSE-CODE", budget.cse_code)
        sub_element(maximum, "CSE-CODE-FACTOR", budget.factor)
    reference_element(node, "BEHAVIOR-REF", behavior_path, dest="SWC-INTERNAL-BEHAVIOR")
    return node


def _emit_swc(
    package: ArxmlPackage,
    swc: SWComponent,
    interface_registry: dict[str, Interface],
    mapping_set_names: frozenset[str] = frozenset(),
    type_registry: DataDescription | None = None,
) -> tuple[etree._Element, etree._Element]:
    """Emit one component plus its implementation sibling into *package*.

    The component type, every port's interface and every ``description`` are judged before the first element is
    created.

    Args:
        mapping_set_names: every declared mapping set. The empty default is **test-only** and fail-closed: a
            component that names a set is refused under it.
        type_registry: the types a port's ``init`` and a variable are shaped by; ``None`` is test-only, likewise.

    Returns:
        The ``(APPLICATION-SW-COMPONENT-TYPE, SWC-IMPLEMENTATION)`` pair, in emission order.

    Raises:
        ValueError: if the component is not an ``application`` SWC, if a port names an undeclared interface, if a
            runnable access entry does not resolve (:func:`_access_point_plan`), if a ``description`` holds a
            character XML 1.0 cannot carry, or if a port ``init`` or a variable needs a *type_registry* and none was
            given.
    """
    _check_swc_type(swc)
    if type_registry is None and any(entry.init is not None for port in swc.ports for entry in port.com_specs):
        raise ValueError(
            f"SWC '{swc.name}' states a port init value in com_specs, and no declared data types were given "
            "to shape it by (a writer defect: every production call passes them)"
        )
    refuse_unrepresentable_text(f"SWC '{swc.name}'", "description", swc.description)
    for port in swc.ports:
        refuse_unrepresentable_text(f"SWC '{swc.name}' port '{port.name}'", "description", port.description)
    for runnable in swc.runnables:
        refuse_unrepresentable_text(f"SWC '{swc.name}' runnable '{runnable.name}'", "description", runnable.description)
    for variable in swc.variables:
        refuse_unrepresentable_text(f"SWC '{swc.name}' variable '{variable.name}'", "description", variable.description)
    for area in swc.exclusive_areas:
        refuse_unrepresentable_text(f"SWC '{swc.name}' exclusive area '{area.name}'", "description", area.description)
    if type_registry is None and swc.variables:
        raise ValueError(
            f"SWC '{swc.name}' declares inter-runnable variables, and no declared data types were given "
            "to type them by (a writer defect: every production call passes them)"
        )
    ports = _ordered_ports(swc)
    interfaces = [_port_interface(swc, port, interface_registry) for port in ports]
    port_interfaces: dict[str, tuple[Any, Interface]] = {}
    for port, iface in zip(ports, interfaces):
        # The first declaration wins, as in every sibling map; a duplicate port
        # name is `check_component_names`' and `ShortNameScope`'s to refuse.
        port_interfaces.setdefault(port.name, (port, iface))
    # Resolve every runnable's entries before the first element is created, so a
    # refused component leaves nothing behind. The result is recomputed at the
    # point of emission (a few dict lookups), keeping the emitters self-contained.
    for runnable in swc.runnables:
        _access_point_plan(swc, runnable, port_interfaces)
        _local_access_plan(swc, runnable)
        _exclusive_area_plan(swc, runnable)

    node = package.create_element(APPLICATION_SWC_TAG, swc.name, swc.uuid, layer=SWC_LAYER)
    set_description(node, swc.description)
    ports_node = sub_element(node, "PORTS")
    port_scope = ShortNameScope(ports_node, f"PORTS of SWC {swc.name!r}")
    for port, iface in zip(ports, interfaces):
        set_uuid(emit_port(port_scope, port, iface, type_registry), port.uuid)
    _emit_internal_behavior(node, swc, port_interfaces, mapping_set_names, type_registry)
    return node, _emit_swc_implementation(package, swc)


def _port_interface(
    swc: SWComponent,
    port: Any,
    interface_registry: dict[str, Interface],
) -> Interface:
    """Resolve a port's declared interface, or raise.

    Raises:
        ValueError: if the interface is not declared in
            ``model_root/interfaces/``.
    """
    if port.interface is None:
        # `interface` is optional at load, for an external stub's port; a
        # declared component's port without one is `port.undeclared-interface`.
        raise ValueError(
            f"SWC '{swc.name}' port '{port.name}' declares no interface; a port of a component that is "
            "not an external stub must name one declared in interfaces/"
        )
    iface = interface_registry.get(port.interface)
    if iface is None:
        raise ValueError(
            f"Interface '{port.interface}' referenced by SWC '{swc.name}' port "
            f"'{port.name}' is not declared in interfaces/"
        )
    return iface


def emit_swcs(
    package: ArxmlPackage,
    swcs: list[SWComponent],
    interface_registry: dict[str, Interface],
    mapping_set_names: frozenset[str] = frozenset(),
    type_registry: DataDescription | None = None,
) -> list[etree._Element]:
    """Emit every non-external component into *package*, in the order they were read.

    Each contributes the component type and its implementation, and its ``{swc}_Timing`` where a runnable declares a
    ``wcet``. **An external stub contributes none**: it is emitted only as a prototype's reference.

    Returns:
        Every emitted element, in emission order.

    Raises:
        ValueError: if a component is not an ``application`` SWC, or a port names an undeclared interface.
    """
    emitted: list[etree._Element] = []
    for swc in swcs:
        if swc.external:
            continue
        emitted.extend(_emit_swc(package, swc, interface_registry, mapping_set_names, type_registry))
        timing = _emit_swc_timing(package, swc)
        if timing is not None:
            emitted.append(timing)
    return emitted
