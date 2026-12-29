"""The readers of a component, a composition and their timing, and of SWCraft's own ``ADMIN-DATA`` markers.

A component's ports and com-specs, runnables and their accesses, events, variables, exclusive areas and
port API options; a composition's prototypes and connectors.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Literal, NamedTuple

from swcraft_tools.arxml_reader.model import (
    ABORT,
    CONSTANT_REFERENCE,
    INIT_VALUE,
    REPORT,
    SHORT_NAME,
    SW_CALIBRATION_ACCESS,
    SYMBOL,
    TYPE_TREF,
    VARIABLE_DATA_PROTOTYPE,
    AssemblyConnectorInfo,
    ClientComSpecInfo,
    ComponentPrototypeInfo,
    CompositionInfo,
    ComSpecInfo,
    ConnectorPortRef,
    ConstantValue,
    DataElementComSpecInfo,
    DelegationConnectorInfo,
    DisabledModeInfo,
    MultidimensionalTimeInfo,
    PortApiOptionInfo,
    PortComSpecInitInfo,
    RawElement,
    ServerComSpecInfo,
    SkipCategory,
    SkipLog,
    SwcAccessInfo,
    SwcAreaRefInfo,
    SwcEventInfo,
    SwcExclusiveAreaInfo,
    SwcInfo,
    SwcLocalAccessInfo,
    SwcPortInfo,
    SwcResultPointInfo,
    SwcRunnableInfo,
    SwcTimingInfo,
    SwcVariableInfo,
    TimingConstraintInfo,
    ar_tag,
    local_tag,
    source_uuid,
)
from swcraft_tools.arxml_reader.number_grammar import (
    INTEGER_SPELLING,
    NUMBER_PADDING,
    declared_text,
    integer_digits,
    parse_float_literal,
    parse_int_literal,
)
from swcraft_tools.arxml_reader.reporting import (
    ACCESS_POINT_DESC_REASON,
    CATEGORY,
    DOCUMENTATION_GROUP_TAGS,
    EVENT_DESC_REASON,
    SELECTED_CHILD,
    SW_IMPL_POLICY,
    VARIABLE_ROLES,
    VARIATION_POINT,
    extract_description,
    extract_long_name,
    first_claimants,
    holds_content,
    in_autosar_namespace,
    record_item,
    report_access_variation_point,
    report_closed_table,
    report_conditional,
    report_documentation_child,
    report_uncarried_description,
    report_unread_child,
    report_unselected_children,
)
from swcraft_tools.arxml_reader.type_readers import (
    find_sw_data_def_props_conditional,
    parse_xsd_boolean,
    read_init_value_ref,
    read_value_specification,
)
from swcraft_tools.arxml_version import (
    HANDLE_TERMINATION_AND_RESTART_LITERALS,
)
from swcraft_tools.capability_markers import OWN_MARKERS, SDG_GID

ADMIN_DATA = ar_tag("ADMIN-DATA")
_SDGS = ar_tag("SDGS")
_SDG = ar_tag("SDG")
_SD = ar_tag("SD")

#: Every ``SD`` ``GID`` :func:`_is_own_marker_sdg` admits in the writer's own group, those of
#: ``capability_markers.OWN_MARKERS``. They come from the leaf ``capability_markers``, which the writer mints from
#: too, because the import side may not depend on the writer package. They are the SHAPE half of the exemption: a
#: ``SWCRAFT`` group holding an ``SD`` of any other ``GID`` stays vendor metadata, is reported, and aborts a
#: component import. The ``SD``'s TEXT is no part of the shape: a marker with an unexpected value is read here and
#: distrusted by the component exchange, which keeps a typo out of the lossy-import abort.
_OWN_MARKER_GIDS = frozenset(marker.sd_gid for marker in OWN_MARKERS)

#: The two ``CATEGORY`` values that name a SWCraft kind on an ``APPLICATION-PRIMITIVE-DATA-TYPE``: ``VALUE``,
#: which the writer emits for both an ``application_type`` and an ``enum``; and ``TEXTTABLE``, the enum spelling
#: of older SWCraft exports, **kept for the note's wording only**, so such an enum is reported as *an enum*
#: re-exported ``VALUE``. It is not a list of legal categories -- ``[constr_1007]``'s table of application data
#: type categories does not list ``TEXTTABLE`` -- and it does not decide whether a note is recorded.
CARRIED_APPLICATION_CATEGORIES = frozenset({"VALUE", "TEXTTABLE"})
_DATA_TYPE_MAPPING_REFS = ar_tag("DATA-TYPE-MAPPING-REFS")
_DATA_TYPE_MAPPING_REF = ar_tag("DATA-TYPE-MAPPING-REF")
_HANDLE_TERMINATION_AND_RESTART = ar_tag("HANDLE-TERMINATION-AND-RESTART")

# --- SWC element content (ports, runnables, events) -------------------------
_PORTS = ar_tag("PORTS")
_PROVIDED_COM_SPECS = ar_tag("PROVIDED-COM-SPECS")
_REQUIRED_COM_SPECS = ar_tag("REQUIRED-COM-SPECS")
_DATA_ELEMENT_REF = ar_tag("DATA-ELEMENT-REF")
_PROVIDED_INTERFACE_TREF = ar_tag("PROVIDED-INTERFACE-TREF")
_REQUIRED_INTERFACE_TREF = ar_tag("REQUIRED-INTERFACE-TREF")
_INTERNAL_BEHAVIORS = ar_tag("INTERNAL-BEHAVIORS")
_SWC_INTERNAL_BEHAVIOR = ar_tag("SWC-INTERNAL-BEHAVIOR")
_EVENTS = ar_tag("EVENTS")
_START_ON_EVENT_REF = ar_tag("START-ON-EVENT-REF")
_PERIOD = ar_tag("PERIOD")
_RUNNABLES = ar_tag("RUNNABLES")
_RUNNABLE_ENTITY = ar_tag("RUNNABLE-ENTITY")
_MINIMUM_START_INTERVAL = ar_tag("MINIMUM-START-INTERVAL")
_SUPPORTS_MULTIPLE_INSTANTIATION = ar_tag("SUPPORTS-MULTIPLE-INSTANTIATION")
_PORT_API_OPTIONS = ar_tag("PORT-API-OPTIONS")

# Raw ARXML tags recognized inside a SWC's PORTS / EVENTS blocks, read whether map_swcs maps or skips them.
# `MAPPED_PORT_KINDS` are the two kinds map_swcs keeps, and so the two a port API option may name a kept port
# of; the PR kind is read and then skipped there.
MAPPED_PORT_KINDS = frozenset({"P-PORT-PROTOTYPE", "R-PORT-PROTOTYPE"})
_PORT_KINDS = MAPPED_PORT_KINDS | {"PR-PORT-PROTOTYPE"}
_EVENT_KINDS = frozenset(
    {
        "TIMING-EVENT",
        "INIT-EVENT",
        "OPERATION-INVOKED-EVENT",
        "DATA-RECEIVED-EVENT",
        # The returns event of an asynchronous call.
        "ASYNCHRONOUS-SERVER-CALL-RETURNS-EVENT",
    }
)

# The COM-SPEC kinds whose INIT-VALUE initializes a sender-receiver DATA ELEMENT, the one subject the model
# carries an init for. Of the twelve *-COM-SPEC element declarations 4.2.2 and 4.3.0 each define, three others
# carry an INIT-VALUE, each for a different subject: PARAMETER-PROVIDE/REQUIRE-COM-SPEC a PARAMETER-REF and
# NV-REQUIRE-COM-SPEC a VARIABLE-REF, none of them a DATA-ELEMENT-REF. NV-PROVIDE-COM-SPEC spells its init
# RAM-BLOCK-INIT-VALUE / ROM-BLOCK-INIT-VALUE, so the kind filter is what drops it. (Resolved through both
# licensed schemas' xs:group chains; a later revision or a vendor extension is outside that resolution.) Their
# ports are already reported by map_swcs against their own unresolvable interface reference.
DATA_ELEMENT_COM_SPEC_KINDS = frozenset({"NONQUEUED-SENDER-COM-SPEC", "NONQUEUED-RECEIVER-COM-SPEC"})
# --- A runnable's access points ---------------------------------------------
# The RUNNABLE-ENTITY containers the model represents, each mapped to the element tags it may hold: a
# VARIABLE-ACCESS for the data containers (the implicit DATA-READ-ACCESSS and DATA-WRITE-ACCESSS included), a
# SYNCHRONOUS- or ASYNCHRONOUS-SERVER-CALL-POINT for the call container. Any other child of one of these
# containers is skipped and reported by `_read_runnable_accesses`. The local variables (`_LOCAL_ACCESS_CONTAINERS`),
# the exclusive area references (`_AREA_REF_ROLES`) and the result points (`_RESULT_POINTS`) have their own
# readers; the other containers a RUNNABLE-ENTITY carries (mode and parameter access, wait points, ...) are not
# read, and each item they hold is a skip entry (`_RUNNABLE_CHILDREN` below).
_ACCESS_CONTAINERS: dict[str, tuple[str, ...]] = {
    "DATA-READ-ACCESSS": ("VARIABLE-ACCESS",),
    "DATA-RECEIVE-POINT-BY-ARGUMENTS": ("VARIABLE-ACCESS",),
    "DATA-RECEIVE-POINT-BY-VALUES": ("VARIABLE-ACCESS",),
    "DATA-SEND-POINTS": ("VARIABLE-ACCESS",),
    "DATA-WRITE-ACCESSS": ("VARIABLE-ACCESS",),
    "SERVER-CALL-POINTS": ("SYNCHRONOUS-SERVER-CALL-POINT", "ASYNCHRONOUS-SERVER-CALL-POINT"),
}
# The RUNNABLE-ENTITY wrapper of the asynchronous calls' result points and the one element tag it may hold; any
# other child is `_read_runnable_result_points`' unrecognized-kind entry.
_RESULT_POINTS = "ASYNCHRONOUS-SERVER-CALL-RESULT-POINTS"
_RESULT_POINT = "ASYNCHRONOUS-SERVER-CALL-RESULT-POINT"
# --- The closed tables of a behaviour's and a runnable's children ------------
# Every direct child of a SWC-INTERNAL-BEHAVIOR and of a RUNNABLE-ENTITY is in one of four groups --
# * READ into the ImportModel;
# * COMPARED against what the writer regenerates (reported wherever the source differs from it, absence
#   included);
# * OWNED ELSEWHERE: ADMIN-DATA, which `_index_named_element` reports;
# * REPORTED: the Identifiable documentation SWCraft does not carry (`_REPORTED_DOCUMENTATION_TAGS`, and a
#   behaviour's own DESC -- a runnable's DESC is read into its description). Each child is ONE skip entry at the
#   parent's path, tagged with the child's tag, and only when it holds text (`report_documentation_child`).
# Any other child that holds an element, text or an attribute is one skip entry per item (`report_unread_child`),
# so a tag the next export brings is reported by construction. Reading a new container means editing THIS table.
# `UUID` is an attribute, never a child, so it has no row. The group is the comment beside each line.
_REPORTED_DOCUMENTATION_TAGS = ("LONG-NAME", "CATEGORY", "INTRODUCTION", "ANNOTATIONS")
_LOCAL_ACCESS_CONTAINERS = ("READ-LOCAL-VARIABLES", "WRITTEN-LOCAL-VARIABLES")
# --- Exclusive areas and the runnables' references to them -------------------
# The SWC-INTERNAL-BEHAVIOR wrapper `EXCLUSIVE-AREAS` (`InternalBehavior.exclusiveArea`) holding EXCLUSIVE-AREAs,
# and the two RUNNABLE-ENTITY wrappers of `ExecutableEntity`'s two references, each holding its one reference tag
# (both schemas: an unbounded choice of the one element). Any other child of the area wrapper is the selecting
# container's line (`SELECTED_CHILD`), and any other child of a reference wrapper is `_read_runnable_area_refs`'
# own line. The nesting orders (`EXCLUSIVE-AREA-NESTING-ORDERS`, a runnable's
# `EXCLUSIVE-AREA-NESTING-ORDER-REFS`) and 4.3.0's `EXCLUSIVE-AREA-POLICYS` stay out of both tables: SWCraft
# models neither, so each item they hold keeps the closed table's unread line.
_AREA_REF_ROLES: dict[str, str] = {
    "CAN-ENTER-EXCLUSIVE-AREA-REFS": "CAN-ENTER-EXCLUSIVE-AREA-REF",
    "RUNS-INSIDE-EXCLUSIVE-AREA-REFS": "RUNS-INSIDE-EXCLUSIVE-AREA-REF",
}
_BEHAVIOUR_CHILDREN = frozenset(
    (
        # read
        "SHORT-NAME",
        "DATA-TYPE-MAPPING-REFS",
        "EVENTS",
        "RUNNABLES",
        "HANDLE-TERMINATION-AND-RESTART",
        # read: each PORT-API-OPTION's raw facts, judged by the mapper
        "PORT-API-OPTIONS",
        # read: the inter-runnable variables
        *VARIABLE_ROLES,
        # read: the exclusive areas
        "EXCLUSIVE-AREAS",
        # compared
        "SUPPORTS-MULTIPLE-INSTANTIATION",
        # owned elsewhere
        "ADMIN-DATA",
        # reported
        *_REPORTED_DOCUMENTATION_TAGS,
        "DESC",
    )
)
_RUNNABLE_CHILDREN = frozenset(
    (
        # read
        "SHORT-NAME",
        "MINIMUM-START-INTERVAL",
        "CAN-BE-INVOKED-CONCURRENTLY",
        "DESC",
        *_ACCESS_CONTAINERS,
        # read: the local variable accesses
        *_LOCAL_ACCESS_CONTAINERS,
        # read: the exclusive area references
        *_AREA_REF_ROLES,
        # read: the asynchronous calls' result points
        _RESULT_POINTS,
        "SYMBOL",
        # owned elsewhere
        "ADMIN-DATA",
        # reported
        *_REPORTED_DOCUMENTATION_TAGS,
    )
)
_LOCAL_VARIABLE_REF = ar_tag("LOCAL-VARIABLE-REF")
_EXCLUSIVE_AREAS = ar_tag("EXCLUSIVE-AREAS")
_EXCLUSIVE_AREA = ar_tag("EXCLUSIVE-AREA")
_SCOPE = ar_tag("SCOPE")
_ACCESSED_VARIABLE = ar_tag("ACCESSED-VARIABLE")
_AUTOSAR_VARIABLE_IREF = ar_tag("AUTOSAR-VARIABLE-IREF")
_PORT_PROTOTYPE_REF = ar_tag("PORT-PROTOTYPE-REF")
_TARGET_DATA_PROTOTYPE_REF = ar_tag("TARGET-DATA-PROTOTYPE-REF")
_OPERATION_IREF = ar_tag("OPERATION-IREF")
_CONTEXT_R_PORT_REF = ar_tag("CONTEXT-R-PORT-REF")
_TARGET_REQUIRED_OPERATION_REF = ar_tag("TARGET-REQUIRED-OPERATION-REF")
# --- The operation event's IREF, concurrency, the queue ---------------------
_CONTEXT_P_PORT_REF = ar_tag("CONTEXT-P-PORT-REF")
_TARGET_PROVIDED_OPERATION_REF = ar_tag("TARGET-PROVIDED-OPERATION-REF")
_CAN_BE_INVOKED_CONCURRENTLY = ar_tag("CAN-BE-INVOKED-CONCURRENTLY")
_OPERATION_REF = ar_tag("OPERATION-REF")
_QUEUE_LENGTH = ar_tag("QUEUE-LENGTH")
_FILTER = ar_tag("FILTER")
_DATA_FILTER_TYPE = ar_tag("DATA-FILTER-TYPE")
_DISABLED_MODE_IREFS = ar_tag("DISABLED-MODE-IREFS")
_DISABLED_MODE_IREF = ar_tag("DISABLED-MODE-IREF")
_CONTEXT_PORT_REF = ar_tag("CONTEXT-PORT-REF")
_CONTEXT_MODE_DECLARATION_GROUP_PROTOTYPE_REF = ar_tag("CONTEXT-MODE-DECLARATION-GROUP-PROTOTYPE-REF")
_TARGET_MODE_DECLARATION_REF = ar_tag("TARGET-MODE-DECLARATION-REF")
#: The four sender/receiver com-spec kinds whose attributes a ``port_com_spec`` entry carries: both directions,
#: non-queued and queued. The two ``QUEUED-*`` kinds hold no ``INIT-VALUE``, so ``DATA_ELEMENT_COM_SPEC_KINDS``
#: leaves them out.
_SENDER_RECEIVER_COM_SPEC_KINDS = frozenset(
    {
        "NONQUEUED-SENDER-COM-SPEC",
        "NONQUEUED-RECEIVER-COM-SPEC",
        "QUEUED-SENDER-COM-SPEC",
        "QUEUED-RECEIVER-COM-SPEC",
    }
)

# --- Composition/prototype/connector element content ------------------------
_COMPONENTS = ar_tag("COMPONENTS")
_SW_COMPONENT_PROTOTYPE = ar_tag("SW-COMPONENT-PROTOTYPE")
_CONNECTORS = ar_tag("CONNECTORS")
_PROVIDER_IREF = ar_tag("PROVIDER-IREF")
_REQUESTER_IREF = ar_tag("REQUESTER-IREF")
_CONTEXT_COMPONENT_REF = ar_tag("CONTEXT-COMPONENT-REF")
_TARGET_P_PORT_REF = ar_tag("TARGET-P-PORT-REF")
_TARGET_R_PORT_REF = ar_tag("TARGET-R-PORT-REF")
_INNER_PORT_IREF = ar_tag("INNER-PORT-IREF")
_OUTER_PORT_REF = ar_tag("OUTER-PORT-REF")
_P_PORT_IN_COMPOSITION_INSTANCE_REF = ar_tag("P-PORT-IN-COMPOSITION-INSTANCE-REF")
_R_PORT_IN_COMPOSITION_INSTANCE_REF = ar_tag("R-PORT-IN-COMPOSITION-INSTANCE-REF")

# Raw ARXML tags recognized inside a composition's CONNECTORS block. Any other connector kind (e.g.
# PASS-THROUGH-SW-CONNECTOR) is not collected, and `read_composition` records a SkipLog entry for it: nested
# content is not subject to KNOWN_ELEMENT_TAGS' gate, and must be reported too.
_CONNECTOR_KINDS = frozenset({"ASSEMBLY-SW-CONNECTOR", "DELEGATION-SW-CONNECTOR"})


def _read_swc_ports(node: ET.Element, swc_path: str, skip_log: SkipLog) -> list[SwcPortInfo]:
    """Read every P-/R-/PR-PORT-PROTOTYPE directly inside `node`'s PORTS block.

    Each port's path is one segment under `swc_path`. A port kind not in `_PORT_KINDS` is skipped and reported,
    never silently ignored."""
    ports: list[SwcPortInfo] = []
    ports_el = node.find(_PORTS)
    if ports_el is None:
        return ports
    for position, child in enumerate(list(ports_el)):
        tag = local_tag(child.tag)
        if tag not in _PORT_KINDS:
            child_name = child.findtext(SHORT_NAME) or "<unnamed>"
            skip_log.record(
                path=f"{swc_path}/{child_name}",
                tag=tag,
                reason="unrecognized port kind inside PORTS",
                category=SkipCategory.NOT_SUPPORTED,
                effect="abort",
            )
            continue
        name = child.findtext(SHORT_NAME) or ""
        if tag == "R-PORT-PROTOTYPE":
            interface_ref = child.findtext(_REQUIRED_INTERFACE_TREF)
        else:
            # PR-PORT-PROTOTYPE carries both refs but has no SWCraft equivalent, so only the provided one is read.
            interface_ref = child.findtext(_PROVIDED_INTERFACE_TREF)
        port_path = f"{swc_path}/{name}"
        com_specs = _read_com_specs(child)
        ports.append(
            SwcPortInfo(
                path=port_path,
                name=name,
                kind=tag,
                interface_ref=interface_ref,
                description=extract_description(child),
                com_spec_inits=_read_port_com_spec_inits(child, port_path, port_position=position),
                server_com_specs=[shape.server for shape in com_specs if shape.server is not None],
                data_element_com_specs=[shape.data for shape in com_specs if shape.data is not None],
                com_spec_shapes=com_specs,
                position=position,
                uuid=source_uuid(child),
            )
        )
    return ports


def _read_com_specs(port: ET.Element) -> list[ComSpecInfo]:
    """Every com-spec of *port*'s two blocks, of every kind, in document order (:class:`ComSpecInfo`).

    One walk reads a com-spec's shape **and** its values: a sender/receiver com-spec's
    :class:`DataElementComSpecInfo`, of either block and every kind of :data:`_SENDER_RECEIVER_COM_SPEC_KINDS`
    (which block a kind may sit in is the mapper's to judge); the :class:`ServerComSpecInfo` of a
    ``SERVER-COM-SPEC`` in the provided block (a server com-spec is a provider's, and its queue length is the one
    ``[constr_1128]`` speaks of); and the :class:`ClientComSpecInfo` of a ``CLIENT-COM-SPEC`` in the required
    block. ``SwcPortInfo``'s two value lists are drawn from this one list, so the three cannot fall out of step.

    Anything outside the AUTOSAR namespace -- a com-spec in a block, a leaf child of a com-spec -- is the index's
    own entry and is read as no com-spec and no value here.
    """
    com_specs: list[ComSpecInfo] = []
    for block_tag in (_PROVIDED_COM_SPECS, _REQUIRED_COM_SPECS):
        block = port.find(block_tag)
        if block is None:
            continue
        for position, com_spec in enumerate(list(block)):
            if not in_autosar_namespace(com_spec):
                continue
            tag = local_tag(com_spec.tag)
            data: DataElementComSpecInfo | None = None
            server: ServerComSpecInfo | None = None
            client: ClientComSpecInfo | None = None
            if tag in _SENDER_RECEIVER_COM_SPEC_KINDS:
                texts: dict[str, str] = {}
                for child in list(com_spec):
                    if in_autosar_namespace(child) and len(child) == 0 and child.text is not None:
                        texts.setdefault(local_tag(child.tag), child.text.strip(NUMBER_PADDING))
                data = DataElementComSpecInfo(
                    com_spec_tag=tag,
                    data_element_ref=com_spec.findtext(_DATA_ELEMENT_REF),
                    texts=texts,
                    filter_is_silent=_filter_is_silent(com_spec),
                    block_tag=local_tag(block_tag),
                    position=position,
                )
            elif tag == "SERVER-COM-SPEC" and block_tag == _PROVIDED_COM_SPECS:
                server = ServerComSpecInfo(
                    operation_ref=com_spec.findtext(_OPERATION_REF),
                    queue_length=declared_text(com_spec, _QUEUE_LENGTH),
                )
            elif tag == "CLIENT-COM-SPEC" and block_tag == _REQUIRED_COM_SPECS:
                client = ClientComSpecInfo(operation_ref=com_spec.findtext(_OPERATION_REF))
            com_specs.append(
                ComSpecInfo(
                    block_tag=local_tag(block_tag),
                    tag=tag,
                    child_tags=tuple(local_tag(child.tag) for child in list(com_spec) if isinstance(child.tag, str)),
                    foreign_child_tags=tuple(
                        local_tag(child.tag)
                        for child in list(com_spec)
                        if isinstance(child.tag, str) and not in_autosar_namespace(child)
                    ),
                    attributes=tuple(local_tag(attribute) for attribute in com_spec.attrib),
                    data=data,
                    server=server,
                    client=client,
                )
            )
    return com_specs


def _filter_is_silent(com_spec: ET.Element) -> bool:
    """No ``FILTER``, or one holding exactly ``DATA-FILTER-TYPE`` ``ALWAYS`` and nothing else.

    ``ALWAYS`` means *no filtering is performed so that the message always passes* (the ``DataFilterTypeEnum``
    table: SWCT R4.2.2 Table 4.66, R4.3.0 Table 4.68), which is what an absent filter means, so such a filter is
    carried by equivalence -- on a ``NONQUEUED-RECEIVER-COM-SPEC`` alone, the one kind both licensed schemas give a
    ``FILTER``. Any other ``DATA-FILTER`` child (``MASK``, ``MAX``, ``MIN``, ``OFFSET``, ``PERIOD``, ``X``), an
    attribute on either element, or another filter type is not.
    """
    filter_el = com_spec.find(_FILTER)
    if filter_el is None:
        return True
    children = list(filter_el)
    return (
        not filter_el.attrib
        and len(children) == 1
        and children[0].tag == _DATA_FILTER_TYPE
        and not children[0].attrib
        and len(children[0]) == 0
        and (children[0].text or "").strip(NUMBER_PADDING) == "ALWAYS"
    )


def _read_port_com_spec_inits(port: ET.Element, port_path: str, *, port_position: int) -> list[PortComSpecInitInfo]:
    """Every DATA-ELEMENT COM-SPEC on `port` that carries an INIT-VALUE.

    A port-level init *overrides* the interface element's own: a definition on the com-spec supersedes one on the
    data prototype (``[TPS_SWCT_01182]``). The model carries it on the port's ``com_specs`` entry.

    A COM-SPEC without an INIT-VALUE contributes nothing. A COM-SPEC outside `DATA_ELEMENT_COM_SPEC_KINDS`
    initializes something that is not a data element (a calibration PARAMETER, an NV block), whose only possible
    verdict would be a defect asserted about a construct AUTOSAR defines without a DATA-ELEMENT-REF.

    **What this does not reach.** A COM-SPEC kind that names a data element and is not one of the two kept tags --
    a vendor extension, or a kind a later AUTOSAR revision adds -- is dropped here with no line of its own; its
    port reports it only when the port's interface could not be mapped. The filter is a claim about AUTOSAR's
    schema, not a measurement: a calibration-heavy export is where the dropped kinds live, and nothing here bounds
    that cost.
    """
    inits: list[PortComSpecInitInfo] = []
    for block_tag in (_PROVIDED_COM_SPECS, _REQUIRED_COM_SPECS):
        block = port.find(block_tag)
        if block is None:
            continue
        for position, com_spec in enumerate(list(block)):
            if local_tag(com_spec.tag) not in DATA_ELEMENT_COM_SPEC_KINDS:
                continue
            if com_spec.find(INIT_VALUE) is None:
                continue
            constant_ref, value, reason = _read_port_init_value(com_spec)
            inits.append(
                PortComSpecInitInfo(
                    port_path=port_path,
                    block_tag=local_tag(block_tag),
                    com_spec_tag=local_tag(com_spec.tag),
                    data_element_ref=com_spec.findtext(_DATA_ELEMENT_REF),
                    constant_ref=constant_ref,
                    # This reason names the inner tags actually found; the importer quotes it, never a guess.
                    unreadable_reason=reason,
                    value=value,
                    position=position,
                    port_position=port_position,
                )
            )
    return inits


def _read_port_init_value(com_spec: ET.Element) -> tuple[str | None, ConstantValue | None, str | None]:
    """A port com-spec's ``INIT-VALUE`` as ``(constant path, value in place, reason)``.

    Exactly one of the three is set. A ``CONSTANT-REFERENCE`` gives its path, or :func:`read_init_value_ref`'s
    reason when it names none; an ``INIT-VALUE`` holding exactly one other value specification is read by
    :func:`read_value_specification` and gives that value or that reader's reason. Anything else -- no child, or
    several -- keeps :func:`read_init_value_ref`'s reason. An element's own ``INIT-VALUE`` is read by
    :func:`read_init_value_ref` alone; an inter-runnable variable's is read by this, because the writer writes a
    variable's value in place, as a com-spec's own.
    """
    init_el = com_spec.find(INIT_VALUE)
    constant_ref, reason = read_init_value_ref(com_spec)
    if constant_ref is not None or init_el is None or init_el.find(CONSTANT_REFERENCE) is not None:
        return constant_ref, None, reason
    children = list(init_el)
    if len(children) != 1:
        return None, None, reason
    value, value_reason = read_value_specification(children[0])
    if value is None:
        return None, None, f"INIT-VALUE written in place was not read: {value_reason}"
    return None, value, None


def _find_internal_behavior(node: ET.Element) -> ET.Element | None:
    """Descend INTERNAL-BEHAVIORS/SWC-INTERNAL-BEHAVIOR, the wrapper a SWC's runnables and events live under.

    Only the first behavior is read; the schema admits more, and every further one is a skip entry of its own
    (`_report_further_behaviours`)."""
    behaviors = node.find(_INTERNAL_BEHAVIORS)
    if behaviors is None:
        return None
    return behaviors.find(_SWC_INTERNAL_BEHAVIOR)


def _behavior_path(swc_path: str, behavior: ET.Element | None) -> str:
    """`behavior`'s path one segment under the SWC, as `_index_named_element` assigns it (SkipLog-consistent)."""
    if behavior is None:
        return swc_path
    name = behavior.findtext(SHORT_NAME)
    return f"{swc_path}/{name}" if name else swc_path


def _read_runnable_accesses(
    r_el: ET.Element, runnable_path: str, claimants: set[int], skip_log: SkipLog
) -> list[SwcAccessInfo]:
    """Read the access containers of one RUNNABLE-ENTITY into `SwcAccessInfo`s, in document order.

    A child of a container that is not one of the element tags the container may hold (`_ACCESS_CONTAINERS`) is
    skipped and reported, never silently ignored. A SHORT-NAME that repeats within one runnable is read **once**,
    the first occurrence: the second is what `_index_named_element` already dropped and reported as a duplicate
    path, and this read walks the raw block, so it re-applies the index's decision instead of reporting the same
    element twice. *claimants* is :func:`first_claimants` of the runnable, which claims a SHORT-NAME across every
    descendant, as the index does, before the tag is looked at. Not reached: an access with no SHORT-NAME element
    has no path to collide on and is always read; an empty one is the index's path `{runnable}/`, claimed like any
    other name. A stated VARIATION-POINT on a read access is one line (`report_access_variation_point`)."""
    accesses: list[SwcAccessInfo] = []
    for container in list(r_el):
        container_tag = local_tag(container.tag)
        expected = _ACCESS_CONTAINERS.get(container_tag)
        if expected is None:
            continue
        for child in list(container):
            tag = local_tag(child.tag)
            short_name = child.findtext(SHORT_NAME)  # None: no element; "": empty, a path to the index
            path = f"{runnable_path}/{short_name or '<unnamed>'}"
            if short_name is not None and id(child) not in claimants:
                continue
            if tag not in expected:
                skip_log.record(
                    path=path,
                    tag=tag,
                    reason=f"unrecognized access kind inside {container_tag} (only {' or '.join(expected)} is read)",
                    category=SkipCategory.NOT_SUPPORTED,
                    effect="abort",
                )
                continue
            if tag == "VARIABLE-ACCESS":
                iref = child.find(f"{_ACCESSED_VARIABLE}/{_AUTOSAR_VARIABLE_IREF}")
                port_ref = iref.findtext(_PORT_PROTOTYPE_REF) if iref is not None else None
                target_ref = iref.findtext(_TARGET_DATA_PROTOTYPE_REF) if iref is not None else None
            else:
                iref = child.find(_OPERATION_IREF)
                port_ref = iref.findtext(_CONTEXT_R_PORT_REF) if iref is not None else None
                target_ref = iref.findtext(_TARGET_REQUIRED_OPERATION_REF) if iref is not None else None
            report_access_variation_point(child, path, tag, skip_log)
            report_uncarried_description(extract_description(child), path, ACCESS_POINT_DESC_REASON, skip_log)
            accesses.append(
                SwcAccessInfo(
                    path=path,
                    name=short_name or "",
                    kind=container_tag,
                    tag=tag,
                    port_ref=port_ref,
                    target_ref=target_ref,
                    # A call point's TIMEOUT as written, judged by the mapper.
                    timeout_text=None if tag == "VARIABLE-ACCESS" else declared_text(child, _TIMEOUT),
                    uuid=source_uuid(child),
                )
            )
    return accesses


def _read_runnable_local_accesses(
    r_el: ET.Element, runnable_path: str, claimants: set[int], skip_log: SkipLog
) -> list[SwcLocalAccessInfo]:
    """Read the two local-variable containers of one RUNNABLE-ENTITY, in document order.

    The port containers' rules (:func:`_read_runnable_accesses`) apply: a child that is not a ``VARIABLE-ACCESS`` is
    an unrecognized-kind entry, and a ``SHORT-NAME`` the runnable already claimed (port accesses share its name
    space) is the index's duplicate line. Every form an access's ``ACCESSED-VARIABLE`` states is recorded
    (:attr:`SwcLocalAccessInfo.reference_forms`). A stated ``SCOPE`` is one line, because the model holds no scope
    and the writer writes none. A stated ``VARIATION-POINT`` is one line (:func:`report_access_variation_point`).
    **Not reached**: inside an access, what the reader does not select (an annotation, say).
    """
    accesses: list[SwcLocalAccessInfo] = []
    for container in list(r_el):
        if not in_autosar_namespace(container):
            continue
        container_tag = local_tag(container.tag)
        if container_tag not in _LOCAL_ACCESS_CONTAINERS:
            continue
        for child in list(container):
            if not in_autosar_namespace(child):
                continue
            tag = local_tag(child.tag)
            short_name = child.findtext(SHORT_NAME)  # None: no element; "": empty, a path to the index
            path = f"{runnable_path}/{short_name or '<unnamed>'}"
            if short_name is not None and id(child) not in claimants:
                continue
            if tag != "VARIABLE-ACCESS":
                skip_log.record(
                    path=path,
                    tag=tag,
                    reason=f"unrecognized access kind inside {container_tag} (only VARIABLE-ACCESS is read)",
                    category=SkipCategory.NOT_SUPPORTED,
                    effect="abort",
                )
                continue
            accessed = child.find(_ACCESSED_VARIABLE)
            forms = (
                tuple(local_tag(form.tag) for form in list(accessed) if in_autosar_namespace(form))
                if accessed is not None
                else ()
            )
            scope = declared_text(child, _SCOPE)
            if scope is not None:
                skip_log.record(
                    path=path,
                    tag="SCOPE",
                    reason=(
                        f"SCOPE {scope} of a VARIABLE-ACCESS in {container_tag} not carried: SWCraft models no "
                        "access scope and writes none"
                    ),
                    category=SkipCategory.NOT_SUPPORTED,
                    effect="abort",
                )
            report_access_variation_point(child, path, tag, skip_log)
            report_uncarried_description(extract_description(child), path, ACCESS_POINT_DESC_REASON, skip_log)
            accesses.append(
                SwcLocalAccessInfo(
                    path=path,
                    name=short_name or "",
                    container=container_tag,
                    tag=tag,
                    reference_forms=forms,
                    variable_ref=accessed.findtext(_LOCAL_VARIABLE_REF) if accessed is not None else None,
                    scope=scope,
                    uuid=source_uuid(child),
                )
            )
    return accesses


def _read_runnable_area_refs(
    r_el: ET.Element, runnable_path: str, claimants: set[int], skip_log: SkipLog
) -> list[SwcAreaRefInfo]:
    """Read the two exclusive area reference wrappers of one RUNNABLE-ENTITY, in document order.

    Each wrapper holds its one reference tag (:data:`_AREA_REF_ROLES`); any other child is one line here, at the
    runnable's path for a reference and at the item's own for a named one (:func:`record_item`, fed by
    *claimants*, the runnable's :func:`first_claimants`), because :func:`_report_unread_runnable` skips a wrapper
    the table reads. A reference is read as written, its text and its ``DEST``; whether it names an area of its own
    behaviour is the mapper's to judge. A reference holds no child, so it has no variation point to report.
    """
    refs: list[SwcAreaRefInfo] = []
    for container in list(r_el):
        if not in_autosar_namespace(container):
            continue
        role = local_tag(container.tag)
        expected = _AREA_REF_ROLES.get(role)
        if expected is None:
            continue
        for item in list(container):
            if not in_autosar_namespace(item):
                continue
            tag = local_tag(item.tag)
            if tag != expected:
                reason = f"unrecognized child inside {role} (only {expected} is read)"
                record_item(item, runnable_path, claimants, reason, skip_log)
                continue
            refs.append(
                SwcAreaRefInfo(path=runnable_path, role=role, tag=tag, ref=item.text or "", dest=item.get("DEST"))
            )
    return refs


def _read_swc_variables(
    behavior: ET.Element | None, behavior_path: str, claimants: set[int], skip_log: SkipLog
) -> list[SwcVariableInfo]:
    """Read every inter-runnable variable of *behavior*, the explicit wrapper's first.

    A variable is a direct child of the behaviour's name space, so *claimants* is the behaviour's
    :func:`first_claimants`: a named variable that is not one repeats a name the index already dropped and
    reported, and is not read. Each variable's own children are judged by the data prototype's closed tables
    (:func:`report_closed_table`, :func:`report_conditional` with ``variable=True``). Every stated
    ``SW-IMPL-POLICY`` is one line, whatever its literal, because the model holds no policy on a variable and the
    writer writes none: ``[constr_2038]`` / ``[constr_2039]`` admit only the default ``standard``, so a
    ``STANDARD`` loses no meaning and is descriptive, any other is behavioural.
    """
    variables: list[SwcVariableInfo] = []
    if behavior is None:
        return variables
    for role in VARIABLE_ROLES:
        for wrapper in behavior.findall(ar_tag(role)):
            for vdp in wrapper.findall(VARIABLE_DATA_PROTOTYPE):
                declared_name = vdp.findtext(SHORT_NAME)
                if declared_name is not None and id(vdp) not in claimants:
                    continue
                name = declared_name or ""
                path = f"{behavior_path}/{name}"
                report_closed_table(vdp, path, "VARIABLE-DATA-PROTOTYPE", skip_log)
                report_conditional(vdp, path, "VARIABLE-DATA-PROTOTYPE", skip_log, variable=True)
                conditional = find_sw_data_def_props_conditional(vdp)
                policy = None if conditional is None else declared_text(conditional, SW_IMPL_POLICY)
                if policy is not None:
                    skip_log.record(
                        f"{path}/SW-DATA-DEF-PROPS",
                        "SW-IMPL-POLICY",
                        f"SW-IMPL-POLICY {policy} on an inter-runnable variable not carried: SWCraft writes none, "
                        "and [constr_2038] / [constr_2039] admit STANDARD alone",
                        category=SkipCategory.NOT_SUPPORTED,
                        effect=REPORT if policy == "STANDARD" else ABORT,
                    )
                constant_ref: str | None = None
                value: ConstantValue | None = None
                reason: str | None = None
                if vdp.find(INIT_VALUE) is not None:
                    constant_ref, value, reason = _read_port_init_value(vdp)
                type_el = vdp.find(TYPE_TREF)
                variables.append(
                    SwcVariableInfo(
                        path=path,
                        name=name,
                        role=role,
                        type_ref=(type_el.text or "") if type_el is not None else "",
                        type_dest=type_el.get("DEST") if type_el is not None else None,
                        description=extract_description(vdp, path, skip_log),
                        init_constant_ref=constant_ref,
                        init_value=value,
                        init_unreadable=reason,
                        sw_impl_policy=policy,
                        sw_calibration_access=(
                            None if conditional is None else declared_text(conditional, SW_CALIBRATION_ACCESS)
                        ),
                        uuid=source_uuid(vdp),
                    )
                )
    return variables


#: The children of an ``EXCLUSIVE-AREA`` someone else reports: the name and the ``DESC`` are read; the
#: documentation group, a ``DESC`` not carried exactly and ``ADMIN-DATA`` are the index's lines; ``VARIATION-POINT``
#: is :func:`report_access_variation_point`'s one line. Anything else is the closed tables' unread line.
_AREA_CHILDREN_REPORTED_ELSEWHERE = frozenset(
    {"SHORT-NAME", "DESC", "ADMIN-DATA", "VARIATION-POINT", *DOCUMENTATION_GROUP_TAGS},
)


def _read_swc_exclusive_areas(
    behavior: ET.Element | None, behavior_path: str, claimants: set[int], skip_log: SkipLog
) -> list[SwcExclusiveAreaInfo]:
    """Read every exclusive area of *behavior*, in document order.

    An area is a direct child of the behaviour's name space, so *claimants* is the behaviour's
    :func:`first_claimants`: a named area that is not one repeats a name the index already dropped and reported,
    and is not read, so every reference to that path binds to the area that claimed it first. A stated
    ``VARIATION-POINT`` is one loss line at the area (:func:`report_access_variation_point`): the area is written
    unconditionally, so its condition is lost.
    """
    areas: list[SwcExclusiveAreaInfo] = []
    if behavior is None:
        return areas
    for wrapper in behavior.findall(_EXCLUSIVE_AREAS):
        for area in wrapper.findall(_EXCLUSIVE_AREA):
            declared_name = area.findtext(SHORT_NAME)
            if declared_name is not None and id(area) not in claimants:
                continue
            name = declared_name or ""
            path = f"{behavior_path}/{name}"
            kept = first_claimants(area)
            for child in list(area):
                if not in_autosar_namespace(child):
                    continue
                tag = local_tag(child.tag)
                if tag in _AREA_CHILDREN_REPORTED_ELSEWHERE:
                    continue
                report_unread_child(child, path, "EXCLUSIVE-AREA", kept, skip_log)
            report_access_variation_point(area, path, "EXCLUSIVE-AREA", skip_log)
            areas.append(
                SwcExclusiveAreaInfo(
                    path=path, name=name, description=extract_description(area), uuid=source_uuid(area)
                )
            )
    return areas


def _read_swc_runnables(
    behavior: ET.Element | None, behavior_path: str, claimants: set[int], skip_log: SkipLog
) -> list[SwcRunnableInfo]:
    """Read every RUNNABLE-ENTITY of *behavior* the index keeps, and report what each carries unread.

    *claimants* is :func:`first_claimants` of the behaviour. A named runnable that is not one is a later
    declaration of a SHORT-NAME the index dropped and reported as a duplicate path, and its children are not
    scanned. After that:

    * the name was taken by an earlier **runnable**: it is still read, because ``map_swcs`` owns that case -- a
      ``duplicate runnable name`` skip that chain-skips every access the declaration carried;
    * the name was taken by an earlier sibling of **another** kind (an event, an exclusive area): it is not read,
      so reader and index agree it was dropped.

    A runnable with no SHORT-NAME element has no path to collide on; it is read, and its children are not scanned
    (the mapper reports its blank name).
    """
    runnables: list[SwcRunnableInfo] = []
    if behavior is None:
        return runnables
    runnables_el = behavior.find(_RUNNABLES)
    if runnables_el is None:
        return runnables
    runnable_names: set[str] = set()
    for r_el in runnables_el.findall(_RUNNABLE_ENTITY):
        declared_name = r_el.findtext(SHORT_NAME)
        claimant = declared_name is None or id(r_el) in claimants
        if not claimant and declared_name not in runnable_names:
            continue
        if declared_name is not None:
            runnable_names.add(declared_name)
        name = declared_name or ""
        min_text = r_el.findtext(_MINIMUM_START_INTERVAL)
        min_start_interval = parse_float_literal(min_text)
        runnable_path = f"{behavior_path}/{name}"
        runnable_claimants = first_claimants(r_el)
        if declared_name is not None and claimant:
            _report_unread_runnable(r_el, runnable_path, runnable_claimants, skip_log)
        concurrency_text = declared_text(r_el, _CAN_BE_INVOKED_CONCURRENTLY)
        concurrency = parse_xsd_boolean(concurrency_text)
        runnables.append(
            SwcRunnableInfo(
                path=runnable_path,
                name=name,
                min_start_interval=min_start_interval,
                description=extract_description(r_el),
                accesses=_read_runnable_accesses(r_el, runnable_path, runnable_claimants, skip_log),
                local_accesses=_read_runnable_local_accesses(r_el, runnable_path, runnable_claimants, skip_log),
                area_refs=_read_runnable_area_refs(r_el, runnable_path, runnable_claimants, skip_log),
                result_points=_read_runnable_result_points(r_el, runnable_path, runnable_claimants, skip_log),
                can_be_invoked_concurrently=concurrency,
                unreadable_concurrency=concurrency_text if concurrency is None else None,
                # The raw text, judged by the mapper.
                symbol=r_el.findtext(SYMBOL),
                unreadable_min_start_interval=min_text if min_text is not None and min_start_interval is None else None,
                uuid=source_uuid(r_el),
            )
        )
    return runnables


def _read_swc_events(behavior: ET.Element | None, behavior_path: str, skip_log: SkipLog) -> list[SwcEventInfo]:
    """Read every TIMING-, INIT-, OPERATION-INVOKED-, DATA-RECEIVED- and ASYNCHRONOUS-SERVER-CALL-RETURNS-EVENT.

    Only those directly inside `behavior`'s EVENTS block are read. Another event kind is skipped and reported, never
    silently ignored. A timing and a data-received event each have a closed table, and so do their disabled modes;
    a data-received event's ``DATA-IREF`` has one of its own (:func:`_read_data_iref`)."""
    events: list[SwcEventInfo] = []
    if behavior is None:
        return events
    events_el = behavior.find(_EVENTS)
    if events_el is None:
        return events
    for child in list(events_el):
        tag = local_tag(child.tag)
        if tag not in _EVENT_KINDS:
            child_name = child.findtext(SHORT_NAME) or "<unnamed>"
            skip_log.record(
                path=f"{behavior_path}/{child_name}",
                tag=tag,
                reason="unrecognized event kind inside EVENTS",
                category=SkipCategory.NOT_SUPPORTED,
                effect="abort",
            )
            continue
        name = child.findtext(SHORT_NAME) or ""
        report_uncarried_description(extract_description(child), f"{behavior_path}/{name}", EVENT_DESC_REASON, skip_log)
        period_text = child.findtext(_PERIOD)
        period = parse_float_literal(period_text)
        context_port_ref = target_operation_ref = None
        if tag == "OPERATION-INVOKED-EVENT":
            # The event's OWN OPERATION-IREF child, never a descendant's.
            iref = child.find(_OPERATION_IREF)
            if iref is not None:
                context_port_ref = iref.findtext(_CONTEXT_P_PORT_REF)
                target_operation_ref = iref.findtext(_TARGET_PROVIDED_OPERATION_REF)
        if tag in _CLOSED_EVENT_KINDS:
            # The event's closed table, and each disabled mode's, keyed at `{event}/DISABLED-MODE-IREFS`.
            report_closed_table(child, f"{behavior_path}/{name}", tag, skip_log)
        data_iref = _DataIref()
        if tag == "DATA-RECEIVED-EVENT":
            # The event's own VARIATION-POINT is one loss line at the event; then its DATA-IREF.
            report_access_variation_point(child, f"{behavior_path}/{name}", tag, skip_log)
            data_iref = _read_data_iref(child, f"{behavior_path}/{name}", skip_log)
        # A returns event's own EVENT-SOURCE-REF, the result point it fires for.
        event_source = child.find(_EVENT_SOURCE_REF) if tag == "ASYNCHRONOUS-SERVER-CALL-RETURNS-EVENT" else None
        disabled_modes: list[DisabledModeInfo] = []
        disabled_el = child.find(_DISABLED_MODE_IREFS)
        if disabled_el is not None:
            for iref in disabled_el.findall(_DISABLED_MODE_IREF):
                if tag in _CLOSED_EVENT_KINDS:
                    report_closed_table(
                        iref,
                        f"{behavior_path}/{name}/DISABLED-MODE-IREFS",
                        "R-MODE-IN-ATOMIC-SWC-INSTANCE-REF",
                        skip_log,
                    )
                disabled_modes.append(
                    DisabledModeInfo(
                        context_port_ref=iref.findtext(_CONTEXT_PORT_REF),
                        mode_group_ref=iref.findtext(_CONTEXT_MODE_DECLARATION_GROUP_PROTOTYPE_REF),
                        mode_ref=iref.findtext(_TARGET_MODE_DECLARATION_REF),
                    )
                )
        events.append(
            SwcEventInfo(
                path=f"{behavior_path}/{name}",
                name=name,
                kind=tag,
                runnable_ref=child.findtext(_START_ON_EVENT_REF),
                period=period,
                context_port_ref=context_port_ref,
                target_operation_ref=target_operation_ref,
                disabled_modes=disabled_modes,
                unreadable_period=period_text if period_text is not None and period is None else None,
                context_r_port_ref=data_iref.context_r_port_ref,
                context_r_port_dest=data_iref.context_r_port_dest,
                target_data_element_ref=data_iref.target_data_element_ref,
                event_source_ref=event_source.text if event_source is not None else None,
                event_source_dest=event_source.get("DEST") if event_source is not None else None,
                uuid=source_uuid(child),
            )
        )
    return events


def _read_data_type_mapping_refs(behavior: ET.Element | None) -> list[str]:
    """Every ``DATA-TYPE-MAPPING-REF`` of one SWC-INTERNAL-BEHAVIOR, in source order.

    A blank or whitespace-only reference names no set and is dropped here.

    What it does **not** read: ``MODE-REQUEST-TYPE-MAP``s, which the model does not hold, and a mapping reference
    on any element other than the component's own behaviour (no other indexed element carries the container).
    """
    if behavior is None:
        return []
    refs_el = behavior.find(_DATA_TYPE_MAPPING_REFS)
    if refs_el is None:
        return []
    return [text.strip() for ref in refs_el.findall(_DATA_TYPE_MAPPING_REF) if (text := ref.text or "").strip()]


def _read_handle_termination_and_restart(
    behavior: ET.Element | None, behavior_path: str, skip_log: SkipLog
) -> str | None:
    """The behaviour's ``HANDLE-TERMINATION-AND-RESTART`` literal, or ``None``.

    Absent is ``None`` and no entry: the element is ``minOccurs="0"`` in both schemas, and an absent value is the
    source saying nothing, never ``NO-SUPPORT``. A literal outside the schema's three is one skip entry naming the
    tag and the value, and ``None``, so nothing is carried that the writer could not emit back.
    """
    if behavior is None:
        return None
    node = behavior.find(_HANDLE_TERMINATION_AND_RESTART)
    if node is None:
        return None
    literal = (node.text or "").strip(NUMBER_PADDING)
    if literal in HANDLE_TERMINATION_AND_RESTART_LITERALS.values():
        return literal
    skip_log.record(
        path=behavior_path,
        tag="HANDLE-TERMINATION-AND-RESTART",
        reason=(
            f"unrecognized HANDLE-TERMINATION-AND-RESTART value '{literal}' "
            f"(expected one of {', '.join(HANDLE_TERMINATION_AND_RESTART_LITERALS.values())})"
        ),
        category=SkipCategory.NOT_SUPPORTED,
        effect="abort",
    )
    return None


def _read_port_api_options(
    behavior: ET.Element | None, behavior_path: str, swc: ET.Element, swc_path: str
) -> list[PortApiOptionInfo]:
    """Every ``PORT-API-OPTION`` of *behavior*, in document order, as raw facts.

    The reader judges nothing about an option: whether it states what no option states -- a kept port, the first
    option for it, exactly three children, no attribute but the reference's ``DEST``, both flags false -- is the
    mapper's decision, because whether a port is kept is decided there. The ports an option's ``PORT-REF`` names
    are read off the component's own ``PORTS`` (``{component}/{SHORT-NAME}``, every kind included) from the XML
    rather than from ``SwcPortInfo``, which holds only the port kinds of ``_PORT_KINDS``. A foreign child of
    ``PORT-API-OPTIONS`` is the closed table's line (:func:`report_unselected_children`), never an option --
    except one whose local name is ``PORT-API-OPTION``: it is read as an option of which nothing is read, every
    child keeping its qualified tag, so the mapper names it at the shared key.
    """
    if behavior is None:
        return []
    kinds_by_path: dict[str, list[str]] = {}
    ports_el = swc.find(_PORTS)
    for port in list(ports_el) if ports_el is not None else []:
        if in_autosar_namespace(port):
            path = f"{swc_path}/{port.findtext(SHORT_NAME) or ''}"
            kinds_by_path.setdefault(path, []).append(local_tag(port.tag))
    options: list[PortApiOptionInfo] = []
    for container in behavior.findall(_PORT_API_OPTIONS):
        for option in container:
            if not isinstance(option.tag, str) or local_tag(option.tag) != "PORT-API-OPTION":
                continue
            read_children = in_autosar_namespace(option)
            children = [child for child in list(option) if isinstance(child.tag, str)]
            # A child outside the AUTOSAR namespace, or any child of an option outside it, keeps its namespace
            # (``{namespace}LOCAL``), as the index spells it: it is never a PORT-REF or a flag.
            tags = tuple(
                local_tag(child.tag) if read_children and in_autosar_namespace(child) else child.tag
                for child in children
            )
            reference: ET.Element | None = None
            attributes = [("PORT-API-OPTION", local_tag(name)) for name in option.attrib]
            flags: dict[str, list[str]] = {"ENABLE-TAKE-ADDRESS": [], "INDIRECT-API": []}
            for child, tag in zip(children, tags, strict=True):
                if tag in flags:
                    flags[tag].append(child.text or "")
                    attributes.extend((tag, local_tag(name)) for name in child.attrib)
                elif tag == "PORT-REF":
                    if reference is None:
                        reference = child
                    attributes.extend((tag, local_tag(name)) for name in child.attrib if name != "DEST")
            port_ref = None if reference is None else (reference.text or "")
            options.append(
                PortApiOptionInfo(
                    container_path=f"{behavior_path}/PORT-API-OPTIONS",
                    port_ref=port_ref,
                    port_ref_dest=None if reference is None else reference.get("DEST"),
                    referenced_kinds=tuple(kinds_by_path.get(port_ref, ())) if port_ref is not None else (),
                    child_tags=tags,
                    stated_attributes=tuple(attributes),
                    enable_take_address=tuple(flags["ENABLE-TAKE-ADDRESS"]),
                    indirect_api=tuple(flags["INDIRECT-API"]),
                )
            )
    return options


def _report_unread_behaviour(
    behavior: ET.Element | None,
    behavior_path: str,
    claimants: set[int],
    skip_log: SkipLog,
) -> None:
    """Report what the closed table says a SWC-INTERNAL-BEHAVIOR's read does not carry.

    *claimants* is :func:`first_claimants` of the behaviour, shared with :func:`_read_swc_runnables`, which
    reports the runnables' own children. **Not reached**: below a read item -- inside an event or a mapping
    reference -- what the reader does not select is still unreported. The documentation group is one entry per
    child with text (:func:`report_documentation_child`).
    """
    if behavior is None:
        return
    for child in list(behavior):
        if not in_autosar_namespace(child):
            continue
        tag = local_tag(child.tag)
        if tag not in _BEHAVIOUR_CHILDREN:
            report_unread_child(child, behavior_path, "SWC-INTERNAL-BEHAVIOR", claimants, skip_log)
        elif tag in _REPORTED_DOCUMENTATION_TAGS or tag == "DESC":
            report_documentation_child(child, behavior_path, "SWC-INTERNAL-BEHAVIOR", skip_log)
        elif tag in SELECTED_CHILD:
            report_unselected_children(child, behavior_path, claimants, skip_log)
    instantiation = behavior.findtext(_SUPPORTS_MULTIPLE_INSTANTIATION)
    if parse_xsd_boolean(instantiation) is not False:
        state = "is absent" if instantiation is None else "is not false"
        skip_log.record(
            path=behavior_path,
            tag="SUPPORTS-MULTIPLE-INSTANTIATION",
            reason=f"SUPPORTS-MULTIPLE-INSTANTIATION {state} -- the writer emits false",
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )


def _report_further_behaviours(swc: ET.Element, swc_path: str, skip_log: SkipLog) -> None:
    """One entry per SWC-INTERNAL-BEHAVIOR after the first (:func:`_find_internal_behavior` reads one).

    The container's choice is unbounded in both schemas, so a component may carry several; SWCraft holds nothing of
    the others. A named one the index dropped as a duplicate path is the index's line.
    """
    behaviors = swc.find(_INTERNAL_BEHAVIORS)
    if behaviors is None:
        return
    further = behaviors.findall(_SWC_INTERNAL_BEHAVIOR)[1:]
    if not further:
        return
    claimants = first_claimants(swc)
    for behavior in further:
        record_item(
            behavior,
            swc_path,
            claimants,
            "a further SWC-INTERNAL-BEHAVIOR of one component is not read by SWCraft -- only the first is read; "
            "not imported or preserved",
            skip_log,
        )


def _report_unread_runnable(r_el: ET.Element, runnable_path: str, claimants: set[int], skip_log: SkipLog) -> None:
    """Report what the closed table says a RUNNABLE-ENTITY's read does not carry.

    The access, local-variable and exclusive area reference containers keep their own unrecognized-kind entries;
    the documentation group is one entry per child with text (:func:`report_documentation_child`), and the
    runnable's ``DESC`` is read into its description. **Not reached**: inside an access point, what the reader does
    not select. ``SYMBOL`` is read as written; only an absent one is a line here, since the attribute has
    multiplicity 1 and the writer then states the runnable's ``SHORT-NAME``.
    """
    for child in list(r_el):
        if not in_autosar_namespace(child):
            continue
        tag = local_tag(child.tag)
        if tag not in _RUNNABLE_CHILDREN:
            report_unread_child(child, runnable_path, "RUNNABLE-ENTITY", claimants, skip_log)
        elif tag in _REPORTED_DOCUMENTATION_TAGS:
            report_documentation_child(child, runnable_path, "RUNNABLE-ENTITY", skip_log)
    if r_el.find(SYMBOL) is not None:
        return
    skip_log.record(
        path=runnable_path,
        tag="SYMBOL",
        reason="SYMBOL is absent -- the writer emits the runnable's SHORT-NAME as its SYMBOL",
        category=SkipCategory.NOT_SUPPORTED,
        effect="abort",
    )


def read_application_swc(entry: RawElement, skip_log: SkipLog) -> SwcInfo:
    node = entry.node
    behavior = _find_internal_behavior(node)
    behavior_path = _behavior_path(entry.path, behavior)
    ports = _read_swc_ports(node, entry.path, skip_log)
    # One claimant set per behaviour, shared by the closed table and the runnables.
    claimants = first_claimants(behavior) if behavior is not None else set()
    _report_unread_behaviour(behavior, behavior_path, claimants, skip_log)
    _report_further_behaviours(node, entry.path, skip_log)
    return SwcInfo(
        path=entry.path,
        name=node.findtext(SHORT_NAME) or "",
        description=entry.description,
        ports=ports,
        runnables=_read_swc_runnables(behavior, behavior_path, claimants, skip_log),
        events=_read_swc_events(behavior, behavior_path, skip_log),
        swcraft_markers=_read_swcraft_markers(behavior),
        data_type_mapping_refs=_read_data_type_mapping_refs(behavior),
        handle_termination_and_restart=_read_handle_termination_and_restart(behavior, behavior_path, skip_log),
        behavior_name=behavior.findtext(SHORT_NAME) if behavior is not None else None,
        port_api_options=_read_port_api_options(behavior, behavior_path, node, entry.path),
        variables=_read_swc_variables(behavior, behavior_path, claimants, skip_log),
        exclusive_areas=_read_swc_exclusive_areas(behavior, behavior_path, claimants, skip_log),
        uuid=source_uuid(node),
    )


def _read_component_prototypes(node: ET.Element, comp_path: str) -> list[ComponentPrototypeInfo]:
    """Read every SW-COMPONENT-PROTOTYPE directly inside `node`'s COMPONENTS block, one segment under `comp_path`."""
    prototypes: list[ComponentPrototypeInfo] = []
    components_el = node.find(_COMPONENTS)
    if components_el is None:
        return prototypes
    for child in components_el.findall(_SW_COMPONENT_PROTOTYPE):
        name = child.findtext(SHORT_NAME) or ""
        type_tref = child.find(TYPE_TREF)
        prototypes.append(
            ComponentPrototypeInfo(
                path=f"{comp_path}/{name}",
                name=name,
                type_ref=(type_tref.text or "") if type_tref is not None else "",
                # The attribute verbatim, never inferred from the path: an absent type resolves against nothing,
                # and the importer writes this string back out as the stub's `external_dest`.
                dest=(type_tref.get("DEST") or "") if type_tref is not None else "",
                description=extract_description(child),
                uuid=source_uuid(child),
            )
        )
    return prototypes


def _read_connector_port_ref(iref_el: ET.Element | None, target_tag: str, stated_direction: str) -> ConnectorPortRef:
    """Read one CONTEXT-COMPONENT-REF + target-port-ref pair directly out of `iref_el`.

    PROVIDER-IREF and REQUESTER-IREF carry the pair unwrapped, unlike INNER-PORT-IREF's
    P-/R-PORT-IN-COMPOSITION-INSTANCE-REF wrapper. The target reference's ``DEST`` is kept verbatim beside the
    direction the element reading it states (`stated_direction`)."""
    if iref_el is None:
        return ConnectorPortRef(component_ref=None, port_ref=None)
    target = iref_el.find(target_tag)
    return ConnectorPortRef(
        component_ref=iref_el.findtext(_CONTEXT_COMPONENT_REF),
        port_ref=iref_el.findtext(target_tag),
        dest=target.get("DEST") if target is not None else None,
        stated_direction=stated_direction,
    )


def _read_assembly_connector(child: ET.Element, comp_path: str) -> AssemblyConnectorInfo:
    name = child.findtext(SHORT_NAME) or ""
    provider = _read_connector_port_ref(child.find(_PROVIDER_IREF), _TARGET_P_PORT_REF, "provide")
    requester = _read_connector_port_ref(child.find(_REQUESTER_IREF), _TARGET_R_PORT_REF, "require")
    return AssemblyConnectorInfo(
        path=f"{comp_path}/{name}",
        name=name,
        provider=provider,
        requester=requester,
        description=extract_description(child),
        uuid=source_uuid(child),
    )


def _read_delegation_connector(child: ET.Element, comp_path: str) -> DelegationConnectorInfo:
    name = child.findtext(SHORT_NAME) or ""
    inner = ConnectorPortRef(component_ref=None, port_ref=None)
    inner_iref_el = child.find(_INNER_PORT_IREF)
    if inner_iref_el is not None:
        # INNER-PORT-IREF wraps its content in a P- or R- variant; the wrapper tag is the only signal of the
        # delegated port's direction here.
        p_wrapper = inner_iref_el.find(_P_PORT_IN_COMPOSITION_INSTANCE_REF)
        if p_wrapper is not None:
            inner = _read_connector_port_ref(p_wrapper, _TARGET_P_PORT_REF, "provide")
        else:
            r_wrapper = inner_iref_el.find(_R_PORT_IN_COMPOSITION_INSTANCE_REF)
            if r_wrapper is not None:
                inner = _read_connector_port_ref(r_wrapper, _TARGET_R_PORT_REF, "require")
    return DelegationConnectorInfo(
        path=f"{comp_path}/{name}",
        name=name,
        inner=inner,
        outer_port_ref=child.findtext(_OUTER_PORT_REF),
        description=extract_description(child),
        uuid=source_uuid(child),
    )


#: The blocks of a composition whose children share its name space, by their tag.
_COMPOSITION_BLOCKS = frozenset({"PORTS", "COMPONENTS", "CONNECTORS"})


def read_composition(entry: RawElement, skip_log: SkipLog) -> CompositionInfo:
    node = entry.node
    assembly_connectors: list[AssemblyConnectorInfo] = []
    delegation_connectors: list[DelegationConnectorInfo] = []
    connectors_el = node.find(_CONNECTORS)
    if connectors_el is not None:
        for child in list(connectors_el):
            tag = local_tag(child.tag)
            if tag not in _CONNECTOR_KINDS:
                # Any other connector kind (e.g. PASS-THROUGH-SW-CONNECTOR) has no SWCraft model, and its presence
                # is still skipped and reported, never dropped in silence.
                child_name = child.findtext(SHORT_NAME) or "<unnamed>"
                skip_log.record(
                    path=f"{entry.path}/{child_name}",
                    tag=tag,
                    reason="unrecognized connector kind inside CONNECTORS",
                    category=SkipCategory.NOT_SUPPORTED,
                    effect="abort",
                )
                continue
            if tag == "ASSEMBLY-SW-CONNECTOR":
                assembly_connectors.append(_read_assembly_connector(child, entry.path))
            else:
                delegation_connectors.append(_read_delegation_connector(child, entry.path))
    return CompositionInfo(
        path=entry.path,
        name=node.findtext(SHORT_NAME) or "",
        description=entry.description,
        ports=_read_swc_ports(node, entry.path, skip_log),
        prototypes=_read_component_prototypes(node, entry.path),
        assembly_connectors=assembly_connectors,
        delegation_connectors=delegation_connectors,
        long_name=extract_long_name(node, entry.path, skip_log),
        uuid=source_uuid(node),
        block_order=tuple(local_tag(child.tag) for child in node if local_tag(child.tag) in _COMPOSITION_BLOCKS),
    )


# ---------------------------------------------------------------------------
# Reading one SWC-TIMING (the execution-time budgets)
# ---------------------------------------------------------------------------

_TIMING_GUARANTEES = "TIMING-GUARANTEES"
_TIMING_REQUIREMENTS = "TIMING-REQUIREMENTS"
_TIMING_ROLES: dict[str, Literal["requirement", "guarantee"]] = {
    _TIMING_GUARANTEES: "guarantee",
    _TIMING_REQUIREMENTS: "requirement",
}
EXECUTION_TIME_CONSTRAINT = "EXECUTION-TIME-CONSTRAINT"
_TIMING_RESOURCE = "TIMING-RESOURCE"
_BEHAVIOR_REF = ar_tag("BEHAVIOR-REF")
_COMPONENT_REF = ar_tag("COMPONENT-REF")
_EXECUTABLE_REF = ar_tag("EXECUTABLE-REF")
_EXECUTION_TIME_TYPE = ar_tag("EXECUTION-TIME-TYPE")
_MAXIMUM = ar_tag("MAXIMUM")
_MINIMUM = ar_tag("MINIMUM")
_CSE_CODE = ar_tag("CSE-CODE")
_CSE_CODE_FACTOR = ar_tag("CSE-CODE-FACTOR")
_TRACE_REFS = ar_tag("TRACE-REFS")
#: The members of an execution-time constraint that scope its maximum, in the order a skip names the first one
#: present.
_SCOPING_MEMBERS = ("TIMING-CONDITION-REF", "COMPONENT-IREF", "VARIATION-POINT")

#: ``xsd:unsignedInt``'s lexical space (XML Schema Part 2, 3.3.22.1, by
#: ``integer``'s rule, 3.3.13.1): an optional sign and decimal digits, leading zeros
#: allowed. Both licensed schemas type ``CSE-CODE`` so (``CSE-CODE-TYPE-STRING--SIMPLE``,
#: XSD R4.2.2:69881, R4.3.0:80472), with the ``collapse`` white-space facet.
_UNSIGNED_INT_SPELLING = re.compile(r"(?P<sign>[+-]?)(?P<digits>[0-9]+)")
#: ``xsd:unsignedInt``'s ``maxInclusive``.
_UNSIGNED_INT_MAX = 4294967295
#: The digits ``_UNSIGNED_INT_MAX`` has: a longer run (leading zeros stripped) is
#: above it, decided before any conversion.
_UNSIGNED_INT_DIGITS = len(str(_UNSIGNED_INT_MAX))


def _read_cse_code(text: str | None) -> int | None:
    """A ``CSE-CODE`` text as the ``xsd:unsignedInt`` it spells, or ``None``.

    Not one of the grammar-taking number helpers (``NumberGrammar``): the field is no ``AR:INTEGER`` but an XML
    Schema built-in type with its own lexical space -- a sign, **``+`` or ``-``**, then decimal digits with leading
    zeros allowed, XML white space collapsed at both ends. So ``026`` is twenty-six here, where ``AR:INTEGER`` reads
    an octal, and ``-0`` and ``-000`` are zero (code ``0``, microseconds); any other negative value, and a value
    above 4294967295, is ``None``. The digit run is measured before it is converted, so an over-long text never
    reaches ``int()``'s digit limit.
    """
    if text is None:
        return None
    match = _UNSIGNED_INT_SPELLING.fullmatch(text.strip(NUMBER_PADDING))
    if match is None:
        return None
    digits = match["digits"].lstrip("0") or "0"
    if len(digits) > _UNSIGNED_INT_DIGITS:
        return None
    value = int(digits)
    if (match["sign"] == "-" and value != 0) or value > _UNSIGNED_INT_MAX:
        return None
    return value


def _read_multidimensional_time(node: ET.Element) -> MultidimensionalTimeInfo:
    """A ``MAXIMUM`` / ``MINIMUM``'s two members (:class:`MultidimensionalTimeInfo`).

    The factor is an ``AR:INTEGER`` (XSD R4.3.0:84186), read by that grammar; the
    code by :func:`_read_cse_code`.
    """
    code_text = node.findtext(_CSE_CODE)
    factor_text = node.findtext(_CSE_CODE_FACTOR)
    factor = parse_int_literal(factor_text, grammar="integer")
    stripped = factor_text.strip(NUMBER_PADDING) if factor_text is not None else ""
    spelling = INTEGER_SPELLING["integer"].fullmatch(stripped)
    overflow: Literal["positive", "negative"] | None = None
    radix_source: str | None = None
    if spelling is not None and factor is None:
        overflow = "negative" if stripped.startswith("-") else "positive"
    elif spelling is not None and integer_digits(spelling)[2] != 10:
        radix_source = stripped
    return MultidimensionalTimeInfo(
        cse_code=_read_cse_code(code_text),
        code_text=code_text,
        cse_factor=factor,
        factor_text=factor_text,
        factor_overflow=overflow,
        factor_radix_source=radix_source,
    )


def _report_timing_loss(path: str, tag: str, reason: str, skip_log: SkipLog) -> None:
    """One descriptive entry for timing content SWCraft does not carry.

    A timing description, condition or resource, and an ``SWC-TIMING``'s own ``DESC`` or ``CATEGORY``: each means
    something only through a constraint, or documents one, so losing it changes no budget.
    """
    skip_log.record(path, tag, reason, category=SkipCategory.NOT_SUPPORTED, effect=REPORT)


#: The reasons of the traceable children of a budget.
_BUDGET_DESC_REASON = "DESC not carried: the model holds no text for an execution-time budget"
_BUDGET_TRACE_REASON = "TRACE-REFS not carried: the model holds no trace for an execution-time budget"


def _budget_category_reason(category: str) -> str:
    return f"CATEGORY {category} not carried: the model holds no category for an execution-time budget"


def _read_timing_constraint(
    el: ET.Element, parent_path: str, role: Literal["requirement", "guarantee"], skip_log: SkipLog
) -> TimingConstraintInfo:
    """One constraint of an ``SWC-TIMING`` (:class:`TimingConstraintInfo`).

    A constraint with no ``SHORT-NAME`` is keyed at *parent_path*, the ``SWC-TIMING``'s, as the index keys unnamed
    content. Only an ``EXECUTION-TIME-CONSTRAINT`` under ``TIMING-REQUIREMENTS`` can become a budget, so only its
    closed table's ``unread`` children are reported here; the mapper skips a guarantee and every other kind whole.
    """
    kind = local_tag(el.tag)
    name = el.findtext(SHORT_NAME) or ""
    path = f"{parent_path}/{name}" if name.strip() else parent_path
    if kind != EXECUTION_TIME_CONSTRAINT:
        return TimingConstraintInfo(path=path, name=name, kind=kind, role=role)
    executable = el.find(_EXECUTABLE_REF)
    maximum = el.find(_MAXIMUM)
    minimum = el.find(_MINIMUM)
    uncarried: list[tuple[str, str]] = []
    if extract_description(el):
        uncarried.append(("DESC", _BUDGET_DESC_REASON))
    category = declared_text(el, CATEGORY)
    if category:
        uncarried.append(("CATEGORY", _budget_category_reason(category)))
    trace = el.find(_TRACE_REFS)
    if trace is not None and holds_content(trace):
        uncarried.append(("TRACE-REFS", _BUDGET_TRACE_REASON))
    if role == "requirement":
        report_closed_table(el, path, kind, skip_log)
    return TimingConstraintInfo(
        path=path,
        name=name,
        kind=kind,
        role=role,
        executable_ref=executable.text if executable is not None else None,
        executable_dest=executable.get("DEST") if executable is not None else None,
        execution_time_type=declared_text(el, _EXECUTION_TIME_TYPE),
        maximum=_read_multidimensional_time(maximum) if maximum is not None else None,
        minimum=_read_multidimensional_time(minimum) if minimum is not None else None,
        scoping=tuple(member for member in _SCOPING_MEMBERS if el.find(ar_tag(member)) is not None),
        uncarried=tuple(uncarried),
    )


#: The reasons for timing content, by the container (or the element) an entry sits in.
_TIMING_CONTENT_REASONS = {
    "TIMING-DESCRIPTIONS": (
        "timing description not carried: SWCraft carries no timing description -- it means something only "
        "through a constraint SWCraft does not carry"
    ),
    "TIMING-CONDITIONS": (
        "timing condition not carried: SWCraft carries no timing condition, and a constraint naming one is skipped"
    ),
    _TIMING_RESOURCE: "timing resource not carried: SWCraft carries no timing resource",
}


def read_swc_timing(entry: RawElement, skip_log: SkipLog) -> SwcTimingInfo:
    """One ``SWC-TIMING`` (:class:`SwcTimingInfo`), and the lines of what it holds that no budget is.

    Every timing description and condition and the resource is one descriptive entry, at the entry's own path when
    named; the element's own ``DESC`` and ``CATEGORY`` are one each. Its closed table's ``unread`` children are
    reported as every closed table's are. Nothing here decides a budget: the constraints are read whole for
    ``swc_mapping``.
    """
    node = entry.node
    path = entry.path
    constraints: list[TimingConstraintInfo] = []
    for child in list(node):
        if not in_autosar_namespace(child):
            continue
        tag = local_tag(child.tag)
        if tag in _TIMING_ROLES:
            constraints.extend(
                _read_timing_constraint(item, path, _TIMING_ROLES[tag], skip_log)
                for item in list(child)
                if in_autosar_namespace(item)
            )
        elif tag in _TIMING_CONTENT_REASONS:
            items = [child] if tag == _TIMING_RESOURCE else [item for item in list(child) if in_autosar_namespace(item)]
            for item in items:
                name = item.findtext(SHORT_NAME) or ""
                _report_timing_loss(
                    f"{path}/{name}" if name.strip() else path,
                    local_tag(item.tag),
                    _TIMING_CONTENT_REASONS[tag],
                    skip_log,
                )
    if entry.description:
        _report_timing_loss(path, "DESC", _BUDGET_DESC_REASON, skip_log)
    category = declared_text(node, CATEGORY)
    if category:
        _report_timing_loss(path, "CATEGORY", _budget_category_reason(category), skip_log)
    report_closed_table(node, path, "SWC-TIMING", skip_log)
    return SwcTimingInfo(
        path=path,
        name=node.findtext(SHORT_NAME) or "",
        behavior_ref=node.findtext(_BEHAVIOR_REF),
        component_ref=node.findtext(_COMPONENT_REF),
        variation_point=node.find(VARIATION_POINT) is not None,
        constraints=constraints,
    )


def _is_own_marker_sdg(el: ET.Element, group: ET.Element) -> bool:
    """Whether *group*, on *el*, is the marker this writer mints.

    Both axes at once, because either alone admits a group SWCraft does not read:

    * the ELEMENT -- `SWC-INTERNAL-BEHAVIOR`, the only element `read_application_swc` reads markers off. A `SWCRAFT`
      group on any other identifiable is metadata another tool wrote under SWCraft's name, and none of it is imported;
    * the SHAPE -- what the writer emits and nothing beside it: a group whose only attribute is `GID`, holding at
      least one child, where EVERY child is an `SD` whose only attribute is `GID`, which holds no element, and
      whose `GID` is one of `_OWN_MARKER_GIDS`, each at most once. One child outside that -- an `SD` of another
      `GID`, a nested `SDG`, an `SDX`, any other element, a second `SD` of a known `GID` or an attribute the
      writer never sets -- makes the whole group foreign, so it is reported and a component import aborts on it.

    The `SD`'s TEXT is not part of the shape: it is the marker's value, and the exchange decides what to do with
    one that is not the writer's (a typo must not turn an importable export into vendor metadata). The character
    data AROUND the `SD`s is part of it: ElementTree exposes it as the group's `.text` and each `SD`'s `.tail`,
    CDATA included, and the writer puts XML white space there and nothing else. Everything around the group is
    :func:`is_the_writers_own_admin_data`'s. What neither reaches is stated in :func:`_index_named_element`.
    """
    if local_tag(el.tag) != "SWC-INTERNAL-BEHAVIOR" or group.get("GID") != SDG_GID:
        return False
    if set(group.attrib) != {"GID"} or len(group) == 0 or not _is_xml_whitespace(group.text):
        return False
    gids = [datum.get("GID") for datum in group]
    return (
        all(
            datum.tag == _SD and set(datum.attrib) == {"GID"} and len(datum) == 0 and _is_xml_whitespace(datum.tail)
            for datum in group
        )
        and all(gid in _OWN_MARKER_GIDS for gid in gids)
        and len(gids) == len(set(gids))
    )


def _is_xml_whitespace(text: str | None) -> bool:
    """Whether *text*, an ElementTree `.text` or `.tail`, is absent or XML white space alone.

    XML's white space is exactly space, tab, carriage return and line feed; `str.isspace`
    would also admit a no-break space, which is character data.
    """
    return text is None or not text.strip(" \t\r\n")


def own_marker_sdgs(el: ET.Element) -> list[ET.Element]:
    """The one `SWCRAFT` group on *el* that :func:`_is_own_marker_sdg` admits -- or none.

    Looked for under EVERY direct `ADMIN-DATA` of *el* and every `SDGS` in each. None when more than one group is
    admitted: the writer mints one `SWCRAFT` group per behaviour and markers are keyed by `GID`, so two groups
    naming the same `SD` would keep one value and drop the other in silence; every such group is then foreign and
    reported.

    This is what is READ. Whether *el*'s block is also admitted without a report is
    :func:`is_the_writers_own_admin_data`'s stricter verdict: a group read here can sit in a block that is
    reported, and the report then says the group beside the foreign content was read.
    """
    groups = [
        group
        for admin in el.findall(ADMIN_DATA)
        for group in admin.findall(f"{_SDGS}/{_SDG}")
        if _is_own_marker_sdg(el, group)
    ]
    return groups if len(groups) <= 1 else []


def is_the_writers_own_admin_data(el: ET.Element) -> bool:
    """Whether *el*'s `ADMIN-DATA` content is exactly the block the writer mints.

    The one positive rule the skip branch turns on. An element carrying no `ADMIN-DATA` child has nothing to judge;
    one carrying any is admitted without a report ONLY when it holds EXACTLY ONE `ADMIN-DATA`, with no attribute and
    nothing but XML white space as its text and its tail, whose only child is EXACTLY ONE `SDGS`, likewise, whose
    only child is EXACTLY ONE `SDG`, with nothing but XML white space as its tail, which :func:`_is_own_marker_sdg`
    admits -- so *el* is a `SWC-INTERNAL-BEHAVIOR` and the group is the writer's own as a whole. Every other shape
    is reported; :func:`foreign_admin_data` only names what it found.

    **What the rule does not reach** is stated for the whole reader in :func:`_index_named_element`: among it, XML
    comments and processing instructions, which the parser discards, so a block carrying one is judged as if it
    were not there.
    """
    admins = el.findall(ADMIN_DATA)
    if len(admins) != 1:
        return False
    (admin,) = admins
    if admin.attrib or not _is_xml_whitespace(admin.text) or not _is_xml_whitespace(admin.tail) or len(admin) != 1:
        return False
    (groups,) = admin
    if (
        groups.tag != _SDGS
        or groups.attrib
        or not _is_xml_whitespace(groups.text)
        or not _is_xml_whitespace(groups.tail)
        or len(groups) != 1
    ):
        return False
    (group,) = groups
    return group.tag == _SDG and _is_xml_whitespace(group.tail) and _is_own_marker_sdg(el, group)


def foreign_admin_data(el: ET.Element) -> list[str]:
    """What in *el*'s `ADMIN-DATA` content is **not** SWCraft's own marker, as the tokens a report names.

    It names; it never decides (:func:`is_the_writers_own_admin_data` does). Every direct `ADMIN-DATA` is read,
    and every `SDGS` in each. The structural tokens come first, once each: `<second ADMIN-DATA>` and
    `<second SDGS>` for a repeated wrapper, `<ADMIN-DATA attribute>` and `<SDGS attribute>` for an attribute on
    one, `<content after ADMIN-DATA>` for character data after the block, `<non-SDGS content>` for anything but
    `SDGS` in `ADMIN-DATA` (an element or character data, a tail after an `SDGS` included), `<non-SDG content>` for
    the same inside `SDGS`, and `<no SDG>` when no `ADMIN-DATA` holds any group. Then the `GID` of every group
    that is not the one :func:`own_marker_sdgs` reads, `<no GID>` for a group without one. The list is never empty
    for a block the rule reports: each way that rule refuses has a token here.
    """
    admins = el.findall(ADMIN_DATA)
    found: list[str] = []
    if len(admins) > 1:
        found.append("<second ADMIN-DATA>")
    for admin in admins:
        if admin.attrib:
            found.append("<ADMIN-DATA attribute>")
        if not _is_xml_whitespace(admin.tail):
            found.append("<content after ADMIN-DATA>")
        if not _is_xml_whitespace(admin.text) or any(
            child.tag != _SDGS or not _is_xml_whitespace(child.tail) for child in admin
        ):
            found.append("<non-SDGS content>")
        blocks = admin.findall(_SDGS)
        if len(blocks) > 1:
            found.append("<second SDGS>")
        for block in blocks:
            if block.attrib:
                found.append("<SDGS attribute>")
            if not _is_xml_whitespace(block.text) or any(
                child.tag != _SDG or not _is_xml_whitespace(child.tail) for child in block
            ):
                found.append("<non-SDG content>")
    groups = [group for admin in admins for group in admin.findall(f"{_SDGS}/{_SDG}")]
    if admins and not groups:
        found.append("<no SDG>")
    own = own_marker_sdgs(el)
    return [
        *dict.fromkeys(found),
        *(group.get("GID") or "<no GID>" for group in groups if not any(group is mine for mine in own)),
    ]


def _read_swcraft_markers(el: ET.Element | None) -> dict[str, str]:
    """`{SD GID: text}` of *el*'s own SWCraft marker group.

    Called on a SWC's SWC-INTERNAL-BEHAVIOR, where the writer puts the marker and the only element on which a
    `SWCRAFT` group is read at all. :func:`own_marker_sdgs` is the lookup the skip branch's suffix uses, so a
    group is read exactly when a report on its block says it is. Reading it in a reported block is deliberate: a
    component import refuses a file without the data-types marker before it aborts on lossy content, and a marker
    the exporter did write must not turn that abort into the earlier-release sentence. Empty for every element
    that carries no such group.
    """
    if el is None:
        return {}
    return {
        gid: datum.text or ""
        for group in own_marker_sdgs(el)
        for datum in group.findall(_SD)
        if (gid := datum.get("GID"))
    }


# ---------------------------------------------------------------------------
# The data-received event's DATA-IREF.
# ---------------------------------------------------------------------------

#: The event kinds with a closed table of their own: each table is applied to the
#: event, and the disabled-mode IREF's table to each of its disabled modes.
_CLOSED_EVENT_KINDS = frozenset({"TIMING-EVENT", "DATA-RECEIVED-EVENT"})
_DATA_IREF = ar_tag("DATA-IREF")
_TARGET_DATA_ELEMENT_REF = ar_tag("TARGET-DATA-ELEMENT-REF")


class _DataIref(NamedTuple):
    """The three :class:`SwcEventInfo` fields a ``DATA-IREF`` gives, each ``None`` when absent."""

    context_r_port_ref: str | None = None
    context_r_port_dest: str | None = None
    target_data_element_ref: str | None = None


def _read_data_iref(event: ET.Element, event_path: str, skip_log: SkipLog) -> _DataIref:
    """The three :class:`SwcEventInfo` fields of one ``DATA-RECEIVED-EVENT``.

    Read at the event's **own** ``DATA-IREF`` child, never a descendant's: the ``CONTEXT-R-PORT-REF`` path as
    written and its ``DEST``, and the ``TARGET-DATA-ELEMENT-REF`` path as written, each ``None`` when absent. The
    ``DATA-IREF``'s own closed table reports what else it holds, keyed at ``{event}/DATA-IREF``. The event's own
    ``VARIATION-POINT`` is the caller's line.
    """
    iref = event.find(_DATA_IREF)
    if iref is None:
        return _DataIref()
    report_closed_table(iref, f"{event_path}/DATA-IREF", "R-VARIABLE-IN-ATOMIC-SWC-INSTANCE-REF", skip_log)
    port = iref.find(_CONTEXT_R_PORT_REF)
    return _DataIref(
        context_r_port_ref=port.text if port is not None else None,
        context_r_port_dest=port.get("DEST") if port is not None else None,
        target_data_element_ref=iref.findtext(_TARGET_DATA_ELEMENT_REF),
    )


# ---------------------------------------------------------------------------
# The asynchronous calls' result points.
# ---------------------------------------------------------------------------

_TIMEOUT = ar_tag("TIMEOUT")
_EVENT_SOURCE_REF = ar_tag("EVENT-SOURCE-REF")
_ASYNCHRONOUS_SERVER_CALL_POINT_REF = ar_tag("ASYNCHRONOUS-SERVER-CALL-POINT-REF")
_RESULT_POINT_DESC_REASON = "DESC not carried: the model holds no text for a result point"


def _read_runnable_result_points(
    r_el: ET.Element, runnable_path: str, claimants: set[int], skip_log: SkipLog
) -> list[SwcResultPointInfo]:
    """Read the ``ASYNCHRONOUS-SERVER-CALL-RESULT-POINTS`` of one RUNNABLE-ENTITY, in order.

    The port access containers' rules (:func:`_read_runnable_accesses`): a child that is not an
    ``ASYNCHRONOUS-SERVER-CALL-RESULT-POINT`` is an unrecognized-kind entry, and a ``SHORT-NAME`` the runnable
    already claimed (result points share its name space with the access points) is the index's duplicate line. A
    stated ``VARIATION-POINT`` is one line, a ``DESC`` another. The call point reference is captured as written,
    with its ``DEST``. **Not reached**: inside a result point, what the reader does not select.
    """
    points: list[SwcResultPointInfo] = []
    for container in list(r_el):
        if not in_autosar_namespace(container) or local_tag(container.tag) != _RESULT_POINTS:
            continue
        for child in list(container):
            if not in_autosar_namespace(child):
                continue
            tag = local_tag(child.tag)
            short_name = child.findtext(SHORT_NAME)  # None: no element; "": empty, a path to the index
            path = f"{runnable_path}/{short_name or '<unnamed>'}"
            if short_name is not None and id(child) not in claimants:
                continue
            if tag != _RESULT_POINT:
                skip_log.record(
                    path=path,
                    tag=tag,
                    reason=f"unrecognized result point kind inside {_RESULT_POINTS} (only {_RESULT_POINT} is read)",
                    category=SkipCategory.NOT_SUPPORTED,
                    effect="abort",
                )
                continue
            report_access_variation_point(child, path, tag, skip_log)
            report_uncarried_description(extract_description(child), path, _RESULT_POINT_DESC_REASON, skip_log)
            reference = child.find(_ASYNCHRONOUS_SERVER_CALL_POINT_REF)
            points.append(
                SwcResultPointInfo(
                    path=path,
                    name=short_name or "",
                    tag=tag,
                    call_point_ref=reference.text if reference is not None else None,
                    call_point_dest=reference.get("DEST") if reference is not None else None,
                )
            )
    return points
