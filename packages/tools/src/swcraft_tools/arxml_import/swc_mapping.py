"""SWC/runnable/event mapping.

The per-element policies of the component mapping; ``swc_mapper.map_swcs()``
applies them, mapping every APPLICATION-SW-COMPONENT-TYPE to a ``SWComponent``
paired with its ``group`` (``ImportedSwc``). A port's interface ref resolves
through the already-mapped ``interfaces`` (``build_interface_path_index``);
a port's mapping is ``port_mapping``'s. ``min_start_interval``/``period`` are
copied as float seconds. An OPERATION-INVOKED-EVENT is bound by exact path or
skipped with a reason.

Depends on ``merge``, ``registry``, ``unresolved`` and ``port_mapping``, not on
``type_mapping``.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any, Literal, NamedTuple, cast

from swcraft_tools.arxml_import.merge import (
    CONFLICT,
    EXCLUDED,
    LAYER_IMPLEMENTATION_TYPES,
    LAYER_INTERFACES,
    MergeDecisions,
)
from swcraft_tools.arxml_import.port_mapping import (
    COM_SPEC_BLOCK,
    F5_NOT_DERIVED,
    F5_REPEATED,
    F5_UNLISTED,
    KEPT_INTERFACE,
    ComSpecMemberMiss,
    HeldStubComSpecs,
    LatePort,
    PortInitEquivalent,
    PortInitLabels,
    PortInitRadix,
    PortOutcome,
    com_spec_entry,
    com_spec_losses,
    disabled_modes,
    gated_port_inits,
    hold_stub_com_specs,
    port_com_specs,
    port_init_lines,
    queued_element,
    queued_elements_without_queue_length,
    report_com_spec_loss,
    report_port_init_label_loss,
    report_refused_combination,
    report_stub_com_spec,
    stub_com_spec_losses,
    stub_member_of,
)
from swcraft_tools.arxml_import.registry import (
    PortInitKey,
    PortInitOutcome,
    Represented,
    VariableTypeOutcome,
    init_radix_line,
)
from swcraft_tools.arxml_import.unresolved import (
    CAUSE_ABSENT,
    UnresolvedReferences,
    UnresolvedReferrer,
    direct_member,
)
from swcraft_tools.arxml_reader import (
    ABORT,
    EXECUTION_TIME_CONSTRAINT,
    REPORT,
    CSInterfaceInfo,
    ImportModel,
    SkipCategory,
    SkipEntry,
    SkipLog,
    SkipReason,
    SRInterfaceInfo,
    StandardRule,
    SwcAreaRefInfo,
    SwcEventInfo,
    SwcInfo,
    SwcLocalAccessInfo,
    SwcPortInfo,
    SwcRunnableInfo,
    SwcTimingInfo,
    TimingConstraintInfo,
    blank_short_name,
    not_supported,
)
from swcraft_tools.arxml_version import HANDLE_TERMINATION_AND_RESTART_LITERALS
from swcraft_tools.execution_budget import (
    CSE_CODE,
    MAX_FACTOR_DIGITS,
    Budget,
    CseNotABudget,
    CseOverTheCap,
    from_cse,
)
from swcraft_tools.guarantee import required, required_instance
from swcraft_tools.identifier import C_IDENTIFIER_PATTERN, check_c_identifier, check_identifier, short_name_key
from swcraft_tools.schema import (
    INTERFACE_KIND_PROSE,
    CallReturnedEvent,
    CanEnterArea,
    CSInterface,
    DataEvent,
    DataReadRef,
    DataWriteRef,
    ExclusiveArea,
    ExternalInterface,
    Interface,
    OperationCallRef,
    OperationEvent,
    Port,
    PortComSpec,
    Runnable,
    RunsInsideArea,
    SWComponent,
    Variable,
    VariableReadRef,
    VariableWriteRef,
)
from swcraft_tools.validator import (
    derived_event_names,
    derived_result_point_name,
    emitted_access_point_names,
    emitted_behavior_name,
    emitted_variable_access_names,
    result_point_entries,
)

#: The XML literal of ``HANDLE-TERMINATION-AND-RESTART`` -> the model's value,
#: the inverse of the writer's table.
HANDLE_TERMINATION_AND_RESTART_VALUES = cast(
    # The writer's table is keyed by the schema field's literals; its annotation says `str`.
    "dict[str, Literal['no_support', 'can_be_terminated', 'can_be_terminated_and_restarted']]",
    {literal: value for value, literal in HANDLE_TERMINATION_AND_RESTART_LITERALS.items()},
)


@dataclass
class ImportedSwc:
    """One mapped SWC paired with its SWCraft ``group`` and the facts its mapping produced.

    ``group`` is a write-time directory parameter (``swc/{group}/``), not a
    field of ``SWComponent``, so it travels beside the model.

    ``path`` is the APPLICATION-SW-COMPONENT-TYPE's own ARXML path (not a
    prototype's): connector resolution keys kept SWCs by path, so a connector to
    a skipped duplicate-named declaration never binds to the surviving one. An
    external stub's ``path`` is the unresolvable ``TYPE-TREF`` itself.

    ``access_collapses``: one lossy-transformation line per access point
    collapsed into an earlier entry of the same ``(list, port, member)``; never
    a skip entry.

    ``queue_length_losses``: one line per kept provide port's ``SERVER-COM-SPEC``
    whose source ``QUEUE-LENGTH`` is not 1, which the export does not carry.
    """

    swc: SWComponent
    group: str
    path: str
    access_collapses: list[str] = field(default_factory=list)
    queue_length_losses: list[str] = field(default_factory=list)
    #: Where each generated element (event, access point) came from, addressed by
    #: runnable, list and index, so a later rename of the component leaves it correct.
    generated_sources: list[GeneratedSource] = field(default_factory=list)
    #: The structured twin of :attr:`queue_length_losses`, one
    #: ``({port}/PROVIDED-COM-SPECS, QUEUE-LENGTH)`` key per line, in the same order.
    queue_length_keys: list[tuple[str, str]] = field(default_factory=list)
    #: One :class:`PortInitRadix` per own init value a kept port carries from a
    #: hexadecimal spelling; carried beside the component so a port in no written
    #: file claims nothing.
    port_init_radix: list[PortInitRadix] = field(default_factory=list)
    #: One :class:`PortInitEquivalent` per own init value a kept port carries by
    #: equivalence with its element's. This holds only while the element keeps its
    #: ``init``; where a later pass drops it, each is named at its key so the port's
    #: source value is never lost without a line.
    port_init_equivalents: list[PortInitEquivalent] = field(default_factory=list)
    #: One :class:`PortInitLabels` per own init value whose ``SHORT-LABEL``s are
    #: lost -- held, not recorded, because the line is true only while the output
    #: holds an ``INIT-VALUE`` at that com-spec (:func:`report_port_init_labels`).
    port_init_labels: list[PortInitLabels] = field(default_factory=list)
    #: Every event, read, write and call through a port whose interface the export
    #: declares nowhere, and every such port's com-spec naming a member, held until
    #: the stub decision or ``import component``'s late pass decides the port
    #: (:func:`finish_stub_members`, :func:`admit_held_records`). Empty once finished.
    held_stub_records: list[HeldStubRecord] = field(default_factory=list)
    held_stub_com_specs: list[HeldStubComSpecs] = field(default_factory=list)
    #: Every kept port whose interface the file declares nowhere, under a policy
    #: that resolves late (``import component``). Its com-specs are held whole,
    #: because the late pass may answer the path with the target project's
    #: declared interface. Empty on ``import model``.
    late_ports: list[LatePort] = field(default_factory=list)
    #: Every com-spec of a kept port naming a member its interface does not
    #: declare, under a late-resolving policy -- a dependency verdict of the late
    #: pass. Empty on ``import model``.
    com_spec_member_misses: list[ComSpecMemberMiss] = field(default_factory=list)
    #: Every event, read, write and call naming a member the file's own interface
    #: at the port's path does not declare, under a late-resolving policy -- a
    #: verdict of the late pass, never an abort. Empty on ``import model``, where
    #: the same shape keeps its abort line.
    behaviour_member_misses: list[UnansweredRecord] = field(default_factory=list)
    #: Where each budget carried onto a runnable came from, one per carried
    #: constraint; the report names the source names and placement the writer
    #: does not keep.
    budget_sources: list[BudgetSource] = field(default_factory=list)
    #: One *Represented in another form* line per budget carried from a CSE code
    #: other than its unit's; carried beside the component so a component in no
    #: written file claims nothing.
    budget_normalizations: list[Represented] = field(default_factory=list)
    #: The radix line of every kept inter-runnable variable whose ``init`` the
    #: source spelled in hexadecimal, octal or binary, by variable name, so the
    #: stub pass can drop the line of an ``init`` it drops.
    variable_init_radix: list[tuple[str, str]] = field(default_factory=list)
    #: Each kept inter-runnable variable's ARXML path, by its name.
    variable_paths: dict[str, str] = field(default_factory=dict)
    #: Every call a result point of the file references, as ``(runnable, port,
    #: operation)``, whether or not the import carried that result point. Tells a
    #: call the file leaves without a result (``[constr_2006]`` at R4.2.2) from one
    #: whose result point the import did not carry.
    stated_result_calls: frozenset[tuple[str, str, str]] = frozenset()


@dataclass(frozen=True)
class BudgetSource:
    """One carried budget's source.

    ``runnable_name`` is the runnable the budget was carried onto; ``timing_path``
    and ``timing_name`` the ``SWC-TIMING`` it sat in and that element's
    ``SHORT-NAME``; ``constraint_path`` and ``constraint_name`` the
    ``EXECUTION-TIME-CONSTRAINT``'s. The writer derives both names
    (``<SWC>_Timing``, ``<runnable>_Budget``) and places the ``SWC-TIMING`` beside
    the component, so each of the three is a report line where the source differs.
    """

    runnable_name: str
    timing_path: str
    timing_name: str
    constraint_path: str
    constraint_name: str


@dataclass(frozen=True)
class HeldStubRecord:
    """An event, a read, a write or a call through a port on a target that may become an interface stub.

    Held because only the stub decision says whether its member is listed;
    :func:`finish_stub_members` then inserts it into the runnable's
    *collection* after ``position`` kept entries, or records its line.

    ``kind`` is the stub list the member would join. ``build`` makes the model
    entry from the **listed** member name only once the stub lists it, so a
    blank or illegal last segment is a line, never an exception; it takes the
    admitting pass's skip log, because a data-received event's disabled modes
    are read as it is built and the mapper's log may be spent by then.
    ``path``, ``tag``, ``name`` are the source element's; ``misdirected`` is
    the line for a port of the wrong direction, or ``None``; ``reason`` and
    ``once_stubbed`` the line when the member is not listed.
    """

    target: str
    kind: str
    member_ref: str
    runnable_name: str
    collection: str
    position: int
    port: str
    build: Callable[[str, SkipLog], OperationEvent | DataEvent | DataReadRef | DataWriteRef | OperationCallRef]
    path: str
    tag: str
    name: str
    misdirected: str | None
    reason: str
    once_stubbed: Callable[[str], str]
    #: A read in the by-value container, whose queued-element combination the
    #: late pass refuses (:func:`admit_held_records`).
    by_value: bool = False
    #: An implicit read, whose queued-element combination (``[constr_2020]``)
    #: the late pass names as the by-value one's.
    implicit_read: bool = False


@dataclass(frozen=True)
class GeneratedSource:
    """One source element the writer derives a name for: where it went in the model, and what the export called it.

    ``collection`` is ``events`` or one of the three access lists; ``runnable_name``
    and ``index`` address the member in the mapped component; ``path``, ``tag``
    and ``name`` are the source element's path, tag and ``SHORT-NAME``.
    """

    runnable_name: str
    collection: str
    index: int
    path: str
    tag: str
    name: str


@dataclass(frozen=True)
class ComponentScope:
    """What every event and access of one component shares while the component is mapped.

    The binding is frozen; ``held`` and ``misses`` are the caller's accumulators, filled in place.

    Attributes:
        swc_name: the component's SHORT-NAME.
        swc_path: the component's source path.
        declared: every path the export declares (:func:`merge.declared_paths`).
        port_by_path: the component's ports by source path, kept or skipped.
        interface_by_name: a kept port's interface by the name ``Port.interface`` carries.
        skip_log: the log every line of the component goes to.
        unresolved: the record of references the export does not resolve, or ``None``.
        held: the events and accesses held for the interface stub decision.
        misses: the members a late-resolving policy answers later.
    """

    swc_name: str
    swc_path: str
    declared: Collection[str]
    port_by_path: dict[str, PortOutcome]
    interface_by_name: dict[str, Interface]
    skip_log: SkipLog
    unresolved: UnresolvedReferences | None
    held: list[HeldStubRecord]
    misses: list[UnansweredRecord]


def parent_package_name(path: str) -> str:
    """Immediate parent AR-PACKAGE short-name of `path`: the SWC's `group`."""
    parts = path.strip("/").split("/")
    return parts[-2] if len(parts) >= 2 else parts[-1]


@dataclass(frozen=True)
class MappedInterfaces:
    """``map_interfaces``' two outputs, which the component and composition mappers take together.

    ``skip_log`` is ``map_interfaces``' own log, which tells which raw interface declarations survived; it
    builds the interface path index (:func:`build_interface_path_index`) and is where a port chained behind a
    skipped interface finds its entry.
    """

    interfaces: list[Interface]
    skip_log: SkipLog


def build_interface_path_index(
    model: ImportModel,
    interfaces: list[Interface],
    iface_skip_log: SkipLog,
    merges: MergeDecisions | None = None,
) -> dict[str, str]:
    """ARXML path -> emitted SWCraft interface name, for the declarations `map_interfaces()` kept.

    Interface names are never renamed, so the index decides only WHICH
    declaration of a bare name survived; a port referencing a skipped
    declaration's path finds no entry. The survivor is not necessarily the
    first: a declaration that failed for content reasons does not claim its
    name. `iface_skip_log` holds one entry per raw declaration that was not
    kept, so a mapped name's surviving path is the one without a skip entry.

    Two merge outcomes leave no skip entry and are excluded here: an
    ``EXCLUDED`` member (a ``--packages`` selection kept another member of a
    conflicting group) and a ``CONFLICT`` member whose bare name a declaration
    of the other interface kind holds. Indexing either would bind a port to an
    element the export never named; the port instead falls through to
    ``unresolved.keep``. An ``ALIAS`` is indexed, because its group's mapped
    element stands for every member path -- but only while the group's primary
    was really mapped: a primary skipped for its own reason (blank member name,
    unresolvable content, bare name held by the other interface kind) leaves its
    aliases without a skip entry, so the primary's skip counts for them too.

    **What this does not reach:** the index relies on ``map_interfaces``
    recording a member-level refusal (a blank operation or argument
    ``SHORT-NAME``) under the operation's path, never the interface's. Nothing
    enforces that convention; a member-level refusal recorded at its owner's
    path would wrongly drop the interface from this index.
    """
    mapped_names = {iface.name for iface in interfaces}
    skipped_paths = {entry.path for entry in iface_skip_log}
    path_to_name: dict[str, str] = {}
    declarations: list[SRInterfaceInfo | CSInterfaceInfo] = [*model.sr_interfaces, *model.cs_interfaces]
    for raw in declarations:
        if raw.name not in mapped_names:
            continue
        if raw.path in skipped_paths:
            continue
        if merges is not None:
            if merges.outcome(raw.path) in (EXCLUDED, CONFLICT):
                continue
            if merges.primary_path(raw.path) in skipped_paths:
                continue
        path_to_name[raw.path] = raw.name
    return path_to_name


def interface_members(iface: Interface) -> tuple[str, frozenset[str]]:
    """(what a member is called, the member names) of one mapped interface.

    Kept apart from `validator/access._interface_members` on purpose: the coverage
    oracle attributes a field read to the module that makes it.
    """
    if iface.kind == "sender_receiver":
        return "data element", frozenset(el.name for el in iface.data_elements)
    client_server = required_instance(iface, CSInterface, "map_interfaces maps no interface stub")
    return "operation", frozenset(op.name for op in client_server.operations)


def undeclared_port_reason(
    subject: str, port_ref: str, *, swc_name: str, swc_path: str, declared: Collection[str]
) -> SkipReason:
    """Why an access or an operation event names no raw port of its component.

    The caller's port index holds every raw port, skipped ones included, so
    this is never a chain behind a skipped port. Decided by where the path points:

    - under the component's own path and declared nowhere in the file
      (*declared*, :func:`merge.declared_paths`):
      :attr:`SkipCategory.OUTSIDE_FILE`. ``SwComponentType.port`` is
      ``atpSplitable`` (SWCT R4.2.2 ``:2732``, R4.3.0 ``:3083``), so another
      file may declare the port;
    - under the component's own path and declared, but not a port the reader
      handed over (a port kind the reader does not recognize, which it
      reports itself): :attr:`SkipCategory.NOT_SUPPORTED`;
    - under any other path: :attr:`SkipCategory.EXPORT_DEFECT`,
      :attr:`StandardRule.INSTANCE_REF_CONTEXT` -- the port is the first
      context element of the reference and the base is the component, so the
      port must be a feature of the component (``[constr_2530]``).

    **What this does not reach:** the parent is compared as a path, exactly;
    a component whose own path the file spells differently from its ports'
    prefix is judged by the spelling.
    """
    parent, _, port_name = port_ref.rpartition("/")
    if parent == swc_path:
        if port_ref in declared:
            return not_supported(
                f"port '{port_name}' is declared on SWC '{swc_name}' but was not imported (reference {port_ref})"
            )
        return SkipReason(
            f"port '{port_name}' is not declared on SWC '{swc_name}' (reference {port_ref})",
            SkipCategory.OUTSIDE_FILE,
        )
    return SkipReason(
        f"{subject} names the port {port_ref}, which is not a port of its own SWC '{swc_name}' ({swc_path})",
        SkipCategory.EXPORT_DEFECT,
        StandardRule.INSTANCE_REF_CONTEXT,
    )


def _build_operation_event(member: str, skip_log: SkipLog, *, port: str, uuid: str | None) -> OperationEvent:
    """A held operation event, built from its listed *member* (*skip_log* unused)."""
    return OperationEvent(type="operation", port=port, operation=member, uuid=uuid)


def collapse_line(
    swc_name: str, runnable_name: str, list_name: str, accessed: str, name: str | None, first: str | None
) -> str:
    """The note of an access entry declared twice and collapsed into its first declaration.

    *accessed* is ``{port}.{member}`` for a port entry, the variable's name for a
    local variable access.
    """
    return (
        f"{swc_name}/{runnable_name}: {list_name} access {accessed} declared twice -- "
        f"'{name or '<unnamed>'}' collapsed into '{first or '<unnamed>'}'"
    )


def unlisted_member_clause(member_ref: str) -> str:
    """Why a record through a port on an external interface stub is not kept: its member is not listed.

    The stub lists the operations or data elements the source names exactly one
    segment under its path, of the kind its ``DEST`` admits; a reference that is
    deeper, of the other kind, through a mode-switch stub, one of two names alike
    but for case, or blank or no legal identifier names nothing the stub holds.
    """
    return (
        f"the stub does not list the member {member_ref} names (a stub lists the operations or data elements "
        "the source names directly under its path, of the kind its DEST admits), so there is no member to "
        "resolve it against"
    )


def chain_member_line(
    unresolved: UnresolvedReferences,
    skip_log: SkipLog,
    path: str,
    tag: str,
    reason: str,
    target: str,
    once_stubbed: Callable[[str], str],
) -> None:
    """The line of an event, a read, a write or a call through a port whose interface the export does not declare.

    Recorded through the policy, which decides the category, and re-worded by
    :meth:`UnresolvedReferences.name_written_stubs` once *target* is a stub the
    import writes.
    """
    unresolved.chain_skip(
        skip_log,
        path,
        tag,
        reason,
        target=target,
        layer=LAYER_INTERFACES,
        once_stubbed=once_stubbed,
        effect="abort",
    )


def map_operation_event(
    scope: ComponentScope,
    event: SwcEventInfo,
    *,
    runnable_name: str,
    position: int,
) -> OperationEvent | None:
    """Bind one ``OPERATION-INVOKED-EVENT`` by exact path, or skip it with a reason.

    The ``CONTEXT-P-PORT-REF`` must be the exact path of one of **this**
    component's ports that ``map_ports`` kept (else a chain-skip carrying the
    port's own reason). Then, in :func:`validator.check_operation_events`' order:

    1. the port's interface is one this export declares. A port kept with the
       export's own path in ``interface`` (an undeclared target) has no
       operation to bind here; if the path may become an external interface
       stub, the operation is staged and the event appended to the *scope*'s ``held``
       at *runnable_name*'s *position* for :func:`finish_stub_members`, otherwise
       its line is recorded at once;
    2. the interface is client/server;
    3. the port is a provide port: a call starts a runnable of the provider;
    4. ``TARGET-PROVIDED-OPERATION-REF`` is *the port's interface path* + the
       name of an operation it declares -- never a bare name, so a path into
       another interface dangles rather than matching by luck.

    An event failing any of them is skipped, so a green import is a green
    model -- except, under a late-resolving policy, an event whose reference sits under the
    port's own interface path and names an operation that interface does not declare: it
    goes to the *scope*'s ``misses`` for the late pass. **Not decided here:** a pair bound twice and the
    signatures of one runnable's operations are ``check-model``'s; an event beside a timing
    or an init event on one runnable is **not judged** -- the RTE specification calls
    mixing unsupported in explanatory text, with no tagged requirement.
    """
    if not event.context_port_ref:
        scope.skip_log.record(
            event.path,
            event.kind,
            "operation event has no CONTEXT-P-PORT-REF in an OPERATION-IREF",
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )
        return None
    if not event.target_operation_ref:
        scope.skip_log.record(
            event.path,
            event.kind,
            "operation event has no TARGET-PROVIDED-OPERATION-REF in an OPERATION-IREF",
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )
        return None
    outcome = scope.port_by_path.get(event.context_port_ref)
    if outcome is None:
        undeclared = undeclared_port_reason(
            "operation event",
            event.context_port_ref,
            swc_name=scope.swc_name,
            swc_path=scope.swc_path,
            declared=scope.declared,
        )
        scope.skip_log.record_reason(event.path, event.kind, undeclared, effect="abort")
        return None
    raw_port, port = outcome.raw, outcome.port
    if port is None:
        root = outcome.skip_entry
        scope.skip_log.record_chained(
            event.path,
            event.kind,
            f"chain-skipped: port '{raw_port.name}' was skipped ({root.reason})",
            root=root,
        )
        return None
    interface = required(port.interface, KEPT_INTERFACE)
    iface = scope.interface_by_name.get(interface)
    if iface is None:
        reason = (
            f"operation event through port '{port.name}' whose interface reference {interface} "
            "is not declared by this export"
        )
        stub_port, target_ref = port, event.target_operation_ref  # the narrowed values the closure binds

        def once_stubbed(stub: str, port: Port = stub_port, ref: str = target_ref) -> str:
            return (
                f"operation event through port '{port.name}' whose interface is the external interface stub "
                f"'{stub}' ({port.interface}): {unlisted_member_clause(ref)}"
            )

        if scope.unresolved is None:
            scope.skip_log.record(event.path, event.kind, reason, category=SkipCategory.NOT_SUPPORTED, effect="abort")
        elif scope.unresolved.cause(interface) == CAUSE_ABSENT:
            # Through a require port the event is dropped with its line, so it lists
            # nothing (as an access does); nor under a late-resolving policy.
            if port.direction == "provide" and not scope.unresolved.resolves_late:
                scope.unresolved.stage_member(
                    interface, kind="operations", member_ref=event.target_operation_ref, port_path=raw_port.path
                )
            scope.held.append(
                HeldStubRecord(
                    target=interface,
                    kind="operations",
                    member_ref=event.target_operation_ref,
                    runnable_name=runnable_name,
                    collection="events",
                    position=position,
                    port=port.name,
                    build=partial(_build_operation_event, port=port.name, uuid=event.uuid),
                    path=event.path,
                    tag=event.kind,
                    name=event.name,
                    misdirected=(
                        f"operation event through {port.direction} port '{port.name}' "
                        "(an operation event needs a provide port)"
                        if port.direction != "provide"
                        else None
                    ),
                    reason=reason,
                    once_stubbed=once_stubbed,
                )
            )
        else:
            chain_member_line(scope.unresolved, scope.skip_log, event.path, event.kind, reason, interface, once_stubbed)
        return None
    if iface.kind != "client_server":
        scope.skip_log.record(
            event.path,
            event.kind,
            f"operation event through port '{port.name}' whose interface '{iface.name}' is "
            f"{INTERFACE_KIND_PROSE[iface.kind]} (an operation event needs a "
            f"{INTERFACE_KIND_PROSE['client_server']} interface)",
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )
        return None
    if port.direction != "provide":
        scope.skip_log.record(
            event.path,
            event.kind,
            f"operation event through {port.direction} port '{port.name}' (an operation event needs a provide port)",
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )
        return None
    _member_word, operations = interface_members(iface)
    parent_path, slash, operation = event.target_operation_ref.rpartition("/")
    if not slash:
        scope.skip_log.record(
            event.path,
            event.kind,
            not_a_path_reason(event.target_operation_ref),
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )
        return None
    if late_member_miss(parent_path, raw_port, operation, operations, scope.unresolved):
        scope.misses.append(
            UnansweredRecord(
                runnable_name=runnable_name,
                collection="events",
                port=port.name,
                member_name=operation,
                is_operation=True,
                interface_name=iface.name,
                tag=event.kind,
            )
        )
        return None
    if parent_path != raw_port.interface_ref or operation not in operations:
        scope.skip_log.record(
            event.path,
            event.kind,
            not_a_member_reason(event.target_operation_ref, "an operation", port.name, iface.name),
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )
        return None
    return OperationEvent(type="operation", port=port.name, operation=operation, uuid=event.uuid)


#: Why a runnable is written with its ``SHORT-NAME`` as its ``SYMBOL``, as a
#: sibling's line names it (:func:`settle_runnable_symbols`).
_ABSENT = "is absent"
_NOT_A_C_IDENTIFIER = "is not a C identifier"
_SHARED = "is shared with another runnable of the component"
_NOT_CARRIED = "was not carried"


def stated_symbol(runnable: SwcRunnableInfo, skip_log: SkipLog) -> tuple[str | None, str | None]:
    """``(text, None)`` when *runnable*'s ``SYMBOL`` is a C identifier **as written**; ``(None, why)`` otherwise.

    *why* is :data:`_ABSENT` or :data:`_NOT_A_C_IDENTIFIER`, the sentence a
    sibling's line quotes.

    The raw text is judged, never a normalized one, so surrounding whitespace,
    an inner space, a line break or an empty element fails it. Such a text is
    dropped with one behavioural line citing the ``CIdentifier`` primitive's
    class table (:attr:`StandardRule.C_IDENTIFIER_FORM`), and the runnable is
    written with its ``SHORT-NAME``. An absent element states nothing here.
    """
    if runnable.symbol is None:
        return None, _ABSENT
    if check_c_identifier(runnable.symbol) is not None:
        skip_log.record(
            runnable.path,
            "SYMBOL",
            f"SYMBOL {runnable.symbol!r} is not a C identifier as written (a CIdentifier follows the pattern "
            f"{C_IDENTIFIER_PATTERN}) -- not carried; the runnable is written with its SHORT-NAME as its SYMBOL",
            category=SkipCategory.EXPORT_DEFECT,
            rule=StandardRule.C_IDENTIFIER_FORM,
            effect=ABORT,
        )
        return None, _NOT_A_C_IDENTIFIER
    return runnable.symbol, None


def settle_runnable_symbols(
    swc_name: str,
    stated: Mapping[str, str | None],
    why_unstated: Mapping[str, str],
    paths: Mapping[str, str],
    skip_log: SkipLog,
) -> dict[str, str | None]:
    """Each kept runnable's ``symbol``, after no two runnables of the component are written with one.

    *stated* maps each kept runnable's name, in document order, to its ``SYMBOL``
    text when that is a C identifier, else ``None``; *why_unstated* says why
    for a runnable stating none. A runnable carries its stated text as its
    ``symbol`` only when it differs from its name (equal writes the same bytes).

    Compared exactly, C being case-sensitive:

    * **the stated texts.** Every runnable of a group of two or more stating one
      text loses its ``symbol`` and gets one line citing ``[constr_2025]``
      (:attr:`StandardRule.SYMBOL_UNIQUE`), with ``[SWS_Rte_03527]`` named as
      support -- also a member whose text equals its own name;
    * **then the written symbols** (``symbol`` when carried, else the name). A
      collision there arises only because SWCraft writes a sibling with its
      name, so the runnable carrying the symbol loses it with a line naming that
      sibling. Repeated until no group remains; it ends, because each pass
      unsets at least one symbol and the names are unique.

    One behavioural line per runnable, so no import reaches
    ``rule:name.duplicate-runnable-symbol``.
    """
    carried: dict[str, str | None] = {
        name: text if text is not None and text != name else None for name, text in stated.items()
    }
    why_by_name: dict[str, str] = dict(why_unstated)

    groups: dict[str, list[str]] = {}
    for name, text in stated.items():
        if text is not None:
            groups.setdefault(text, []).append(name)
    for text, names in groups.items():
        if len(names) < 2:
            continue
        for name in names:
            others = ", ".join(repr(other) for other in names if other != name)
            skip_log.record(
                paths[name],
                "SYMBOL",
                f"SYMBOL {text!r} is stated by {len(names)} runnables of component '{swc_name}' (also {others}): "
                "one component's runnables share its symbol, so their combinations are not unique, and an RTE "
                "supports no two runnables with one entry point ([SWS_Rte_03527]) -- each is written with its "
                "own SHORT-NAME as its SYMBOL",
                category=SkipCategory.EXPORT_DEFECT,
                rule=StandardRule.SYMBOL_UNIQUE,
                effect=ABORT,
            )
            carried[name] = None
            why_by_name[name] = _SHARED

    while True:
        written: dict[str, list[str]] = {}
        for name, symbol in carried.items():
            written.setdefault(symbol if symbol is not None else name, []).append(name)
        dropped = False
        for symbol, names in written.items():
            if len(names) < 2:
                continue
            # Exactly one runnable of the group is written with its name: names are
            # unique, and equal stated texts were dropped above.
            (sibling,) = [name for name in names if carried[name] is None]
            for name in names:
                if carried[name] is None:
                    continue
                skip_log.record(
                    paths[name],
                    "SYMBOL",
                    f"SYMBOL {symbol!r} not carried: runnable '{sibling}' of component '{swc_name}' is written "
                    f"with its SHORT-NAME as its SYMBOL because its own SYMBOL {why_by_name[sibling]}, and two "
                    "runnables of one component may not share an entry point -- the runnable is written with its "
                    "SHORT-NAME as its SYMBOL",
                    category=SkipCategory.NOT_SUPPORTED,
                    effect=ABORT,
                )
                carried[name] = None
                why_by_name[name] = _NOT_CARRIED
                dropped = True
        if not dropped:
            return carried


def data_type_mappings(
    raw: SwcInfo,
    name_by_path: dict[str, str],
    unresolved: UnresolvedReferences | None,
) -> list[str]:
    """``swc.data_type_mappings`` for one component, in the export's own order.

    A reference that does not resolve is written as the export spelled it,
    under the role ``swc.data_type_mappings``, and ``check-model`` reports it
    under ``rule:swc.unknown-mapping-set``. A reference the export declares and
    this import skipped for its own reason (a blank ``SHORT-NAME``, a duplicate
    name) is **dropped**, and the set's own skip entry says why; a member of a
    **conflicting group** is kept as its path.

    The list and its staging are de-duplicated, because ``SWComponent`` refuses
    a set named twice and two refs onto one merged group resolve to one name.
    The referrer's tag is exactly ``APPLICATION-SW-COMPONENT-TYPE``, the one tag
    a ``SwcInfo`` is read from.
    """
    names: list[str] = []
    for ref in raw.data_type_mapping_refs:
        name = name_by_path.get(ref)
        staged = False
        if name is None and unresolved is not None:
            name = unresolved.answer(ref, role="swc.data_type_mappings")
            staged = name is not None
        if name is None or name in names:
            continue
        names.append(name)
        if staged:
            unresolved = required(unresolved, "data_type_mappings stages a name only from an unresolved policy")
            unresolved.keep(
                ref,
                UnresolvedReferrer(
                    path=raw.path,
                    tag="APPLICATION-SW-COMPONENT-TYPE",
                    attribute="DATA-TYPE-MAPPING-REF",
                    field="swc.data_type_mappings",
                ),
            )
    return names


# ---------------------------------------------------------------------------
# Inter-runnable variables and the runnables' local accesses
# ---------------------------------------------------------------------------

#: A variable's ``access``, by the wrapper the export put it in (``[TPS_SWCT_01052]``).
_VARIABLE_ACCESS_BY_ROLE: dict[str, Literal["explicit", "implicit"]] = {
    "EXPLICIT-INTER-RUNNABLE-VARIABLES": "explicit",
    "IMPLICIT-INTER-RUNNABLE-VARIABLES": "implicit",
}
#: The list a local access lands in, by its container (``[TPS_SWCT_01053]``).
_LOCAL_ACCESS_LIST: dict[str, str] = {
    "READ-LOCAL-VARIABLES": "reads_variables",
    "WRITTEN-LOCAL-VARIABLES": "writes_variables",
}


class MappedVariables(NamedTuple):
    """What :func:`map_variables` decided for one component's variables."""

    variables: list[Variable]
    #: The kept variable's name, by its ARXML path -- what a ``LOCAL-VARIABLE-REF`` names.
    name_by_path: dict[str, str]
    #: The entry of every variable skipped, by its path: what an access of it is chained to.
    skipped: dict[str, tuple[str, SkipEntry]]
    #: The radix lines of the kept variables' values, by the variable's name.
    radix_lines: list[tuple[str, str]]


def _variable_init_through_an_unresolved_type(target: str) -> str:
    """The line of a variable's ``INIT-VALUE`` dropped because its unresolved type was kept as a path."""
    return (
        f"INIT-VALUE not carried: the variable's type {target} is declared nowhere in this file, so no value can be "
        "shaped against it"
    )


def _variable_init_on_a_stub(stub: str, target: str) -> str:
    """The same line once *target* is the external type stub *stub* (``rule:interface.init-on-external-type``)."""
    return (
        f"INIT-VALUE not carried: the variable is typed by the external type stub '{stub}' ({target}), whose content "
        "the export does not declare, so no value can be shaped against it"
    )


def map_variables(
    raw: SwcInfo,
    variable_types: Mapping[str, VariableTypeOutcome],
    unresolved: UnresolvedReferences | None,
    skip_log: SkipLog,
) -> MappedVariables:
    """Every inter-runnable variable of *raw*, kept or skipped with a reason.

    The type and the value are ``type_mapping.map_variable_types``' decision
    (*variable_types*, keyed by the variable's path); this records every line of
    a kept variable -- a refused ``init`` (the variable kept without it), the
    value's descriptive lines. A type the file declares nowhere whose ``DEST`` is
    no application kind is kept as its path under the role
    ``swc.variable.implementation_type``; the ``init`` such a variable states
    cannot be shaped and is one line, re-worded if the path becomes a stub.
    Every other skip is one entry at the variable, which its accesses chain to.

    What this does not reach: two variables of one name are the index's line
    (the reader keeps the first); two whose names differ only in case are both
    kept, for ``check-model``'s ``name.name-space-collision``.
    """
    variables: list[Variable] = []
    name_by_path: dict[str, str] = {}
    skipped: dict[str, tuple[str, SkipEntry]] = {}
    radix_lines: list[tuple[str, str]] = []
    for raw_variable in raw.variables:
        if not raw_variable.name or not raw_variable.name.strip():
            entry = skip_log.record_reason(
                raw_variable.path, "VARIABLE-DATA-PROTOTYPE", blank_short_name(), effect="abort"
            )
            skipped[raw_variable.path] = (raw_variable.name, entry)
            continue
        outcome = variable_types.get(raw_variable.path)
        if outcome is None:
            # Unreachable through both importers; a hand-built call that decides
            # none gets a skip rather than a guess or a KeyError.
            outcome = VariableTypeOutcome(skip=not_supported("its type was not decided by this import"))
        type_name = outcome.type_name
        init = outcome.init
        if type_name is None:
            kept = None
            if outcome.keep_target is not None and unresolved is not None:
                kept = unresolved.keep(
                    outcome.keep_target,
                    UnresolvedReferrer(
                        path=raw.path,
                        tag="APPLICATION-SW-COMPONENT-TYPE",
                        attribute="TYPE-TREF",
                        field="swc.variable.implementation_type",
                        member=raw_variable.name,
                    ),
                    occurrence=raw_variable.path,
                )
                # Any stated INIT-VALUE, an unreadable one included: none can be
                # shaped against a path, and none goes without a line.
                if kept is not None and (
                    raw_variable.init_constant_ref is not None
                    or raw_variable.init_value is not None
                    or raw_variable.init_unreadable is not None
                ):
                    unresolved.chain_skip(
                        skip_log,
                        raw_variable.path,
                        "INIT-VALUE",
                        _variable_init_through_an_unresolved_type(kept),
                        target=kept,
                        layer=LAYER_IMPLEMENTATION_TYPES,
                        once_stubbed=partial(_variable_init_on_a_stub, target=kept),
                        effect="abort",
                    )
            if kept is None:
                reason = outcome.skip or not_supported("its type was not decided by this import")
                entry = skip_log.record_reason(raw_variable.path, "VARIABLE-DATA-PROTOTYPE", reason, effect="abort")
                skipped[raw_variable.path] = (raw_variable.name, entry)
                continue
            type_name = kept
        elif outcome.init_reason is not None:
            skip_log.record_reason(raw_variable.path, "INIT-VALUE", outcome.init_reason, effect="abort")
        else:
            for path, tag, line in outcome.lines:
                skip_log.record(path, tag, line.text, category=line.category, rule=line.rule, effect=REPORT)
            if outcome.radix_spellings:
                radix_lines.append((raw_variable.name, init_radix_line(raw_variable.path, outcome.radix_spellings)))
        application = outcome.type_name is not None and outcome.application
        variables.append(
            Variable(
                uuid=raw_variable.uuid,
                name=raw_variable.name,
                access=_VARIABLE_ACCESS_BY_ROLE[raw_variable.role],
                application_type=type_name if application else None,
                implementation_type=None if application else type_name,
                init=init,
                description=raw_variable.description,
                sw_calibration_access=outcome.sw_calibration_access,
            )
        )
        name_by_path[raw_variable.path] = raw_variable.name
    return MappedVariables(variables, name_by_path, skipped, radix_lines)


def _local_access_target(access: SwcLocalAccessInfo, behaviour_paths: Collection[str]) -> str | SkipReason:
    """The variable path a local access is bound to, or why it cannot be carried.

    ``AUTOSAR-VARIABLE-REF`` is a sequence, so every form it states is judged:
    a form other than ``LOCAL-VARIABLE-REF`` -- an instance reference, an access
    into a sub-element -- breaks ``[TPS_SWCT_01521]`` whether or not a local
    reference stands beside it; a local reference naming no variable of the
    access's own behaviour breaks ``[constr_2026]``.
    """
    others = [form for form in access.reference_forms if form != "LOCAL-VARIABLE-REF"]
    if others:
        return SkipReason(
            f"a local variable access states {', '.join(others)}, and only LOCAL-VARIABLE-REF references an "
            "inter-runnable variable",
            SkipCategory.EXPORT_DEFECT,
            StandardRule.LOCAL_VARIABLE_REFERENCE,
        )
    if not access.variable_ref:
        return not_supported("the local variable access states no LOCAL-VARIABLE-REF")
    if access.variable_ref not in behaviour_paths:
        return SkipReason(
            f"its LOCAL-VARIABLE-REF {access.variable_ref} names no inter-runnable variable of its own behaviour",
            SkipCategory.EXPORT_DEFECT,
            StandardRule.LOCAL_VARIABLE_OWNER,
        )
    return access.variable_ref


def map_local_accesses(
    scope: ComponentScope,
    runnable_name: str,
    accesses: Sequence[SwcLocalAccessInfo],
    mapped: MappedVariables,
    behaviour_paths: Collection[str],
) -> tuple[list[VariableReadRef], list[VariableWriteRef], list[str], list[GeneratedSource]]:
    """One runnable's local accesses as its ``reads_variables`` / ``writes_variables``.

    Bound by exact path to a variable of the same behaviour (*behaviour_paths*
    holds every variable path read there, kept or not). An access of a skipped
    variable is chained to the variable's entry. A second access to one variable
    in one container collapses into the first, one lossy-transformation line and
    never a skip, since an entry's identity is its variable. Each kept entry has
    a :class:`GeneratedSource`.
    """
    lists: dict[str, list[tuple[str, str | None]]] = {"reads_variables": [], "writes_variables": []}
    first_name: dict[tuple[str, str], str] = {}
    collapses: list[str] = []
    sources: list[GeneratedSource] = []
    for access in accesses:
        target = _local_access_target(access, behaviour_paths)
        if isinstance(target, SkipReason):
            scope.skip_log.record_reason(access.path, access.tag, target, effect="abort")
            continue
        if target in mapped.skipped:
            variable_name, root = mapped.skipped[target]
            scope.skip_log.record_chained(
                access.path,
                access.tag,
                f"chain-skipped: inter-runnable variable '{variable_name}' was skipped ({root.reason})",
                root=root,
            )
            continue
        variable = mapped.name_by_path[target]
        list_name = _LOCAL_ACCESS_LIST[access.container]
        key = (list_name, variable)
        if key in first_name:
            collapses.append(
                collapse_line(scope.swc_name, runnable_name, list_name, variable, access.name, first_name[key])
            )
            continue
        first_name[key] = access.name
        sources.append(
            GeneratedSource(runnable_name, list_name, len(lists[list_name]), access.path, access.tag, access.name)
        )
        lists[list_name].append((variable, access.uuid))
    return (
        [VariableReadRef(variable=variable, uuid=uuid) for variable, uuid in lists["reads_variables"]],
        [VariableWriteRef(variable=variable, uuid=uuid) for variable, uuid in lists["writes_variables"]],
        collapses,
        sources,
    )


# ---------------------------------------------------------------------------
# Exclusive areas and the runnables' references to them
# ---------------------------------------------------------------------------

#: The list a reference lands in, by its wrapper (``ExecutableEntity``'s two references).
_AREA_REF_LIST: dict[str, Literal["can_enter", "runs_inside"]] = {
    "CAN-ENTER-EXCLUSIVE-AREA-REFS": "can_enter",
    "RUNS-INSIDE-EXCLUSIVE-AREA-REFS": "runs_inside",
}


class MappedAreas(NamedTuple):
    """What :func:`map_exclusive_areas` decided for one component's areas."""

    areas: list[ExclusiveArea]
    #: The kept area's name, by its ARXML path -- what a reference names.
    name_by_path: dict[str, str]
    #: The entry of every area skipped, by its path: what a reference to it is chained to.
    skipped: dict[str, tuple[str, SkipEntry]]
    #: Every area path the reader read in the behaviour, kept or skipped.
    area_paths: frozenset[str]


def map_exclusive_areas(raw: SwcInfo, skip_log: SkipLog) -> MappedAreas:
    """Every exclusive area of *raw*, kept with its description or skipped with a reason.

    An area is its name and its ``DESC`` (``[TPS_SWCT_01031]``; no attribute of
    its own outside variability), so the one skip is a missing or blank
    ``SHORT-NAME``, which each reference to it is chained to.

    What this does not reach: two areas of one name are the index's line (the
    reader keeps the first); an area named like a runnable or an event of its
    behaviour claims the path before them; an area named like an earlier named
    child of another kind (a ``CONSTANT-MEMORYS`` item, say) is the index's
    dropped declaration and is not read, so a reference to it is skipped
    unchained; names differing only in case are both kept, for ``check-model``'s
    ``name.name-space-collision``.
    """
    areas: list[ExclusiveArea] = []
    name_by_path: dict[str, str] = {}
    skipped: dict[str, tuple[str, SkipEntry]] = {}
    for raw_area in raw.exclusive_areas:
        if not raw_area.name.strip():
            entry = skip_log.record_reason(raw_area.path, "EXCLUSIVE-AREA", blank_short_name(), effect="abort")
            skipped[raw_area.path] = (raw_area.name, entry)
            continue
        areas.append(ExclusiveArea(name=raw_area.name, description=raw_area.description, uuid=raw_area.uuid))
        name_by_path[raw_area.path] = raw_area.name
    return MappedAreas(areas, name_by_path, skipped, frozenset(area.path for area in raw.exclusive_areas))


def _area_ref_skip(ref: SwcAreaRefInfo, area_paths: Collection[str]) -> SkipReason | None:
    """Why an exclusive area reference cannot be carried, or ``None``.

    It must name an ``EXCLUSIVE-AREA`` (the one ``DEST`` both schemas admit) of the runnable's own
    behaviour -- ``InternalBehavior``'s table says the area *is local to the component*; no numbered
    rule of either release states that, so each refusal is SWCraft's, never cited as the file's
    defect. ``ref.path`` is the runnable's own path, so its parent is the behaviour's path.
    """
    if not ref.ref:
        return not_supported(f"{ref.tag} names no exclusive area")
    if ref.dest != "EXCLUSIVE-AREA":
        stated = "no DEST" if ref.dest is None else f"DEST {ref.dest!r}"
        return not_supported(f"{ref.tag} {ref.ref} states {stated}, and only EXCLUSIVE-AREA names an exclusive area")
    behaviour_path = ref.path.rpartition("/")[0]
    if ref.ref.rpartition("/")[0] != behaviour_path:
        return not_supported(
            f"{ref.tag} {ref.ref} names an exclusive area outside its own behaviour -- an exclusive area is local "
            "to its component"
        )
    if ref.ref not in area_paths:
        return not_supported(f"{ref.tag} {ref.ref} names no exclusive area its behaviour declares")
    return None


def _area_collapse_line(swc_name: str, runnable_name: str, list_name: str, area: str, tag: str) -> str:
    """The note of a reference repeated in one wrapper, collapsed into the first."""
    return (
        f"{swc_name}/{runnable_name}: {list_name} entry {area} declared twice -- the repeated {tag} collapsed "
        "into the first"
    )


def map_area_refs(
    swc_name: str,
    runnable_name: str,
    refs: Sequence[SwcAreaRefInfo],
    mapped: MappedAreas,
    skip_log: SkipLog,
) -> tuple[list[CanEnterArea], list[RunsInsideArea], list[str]]:
    """One runnable's exclusive area references as its ``can_enter`` / ``runs_inside``.

    Bound by exact path to an area of the same behaviour. A reference to a
    skipped area is chained to the area's entry; a second reference to one area
    in one wrapper collapses into the first (one lossy-transformation line, never
    a skip). One area named in both roles is imported as it is: no rule of
    either release forbids it.
    """
    lists: dict[str, list[str]] = {"can_enter": [], "runs_inside": []}
    collapses: list[str] = []
    for ref in refs:
        reason = _area_ref_skip(ref, mapped.area_paths)
        if reason is not None:
            skip_log.record_reason(ref.path, ref.tag, reason, effect="abort")
            continue
        if ref.ref in mapped.skipped:
            area_name, root = mapped.skipped[ref.ref]
            skip_log.record_chained(
                ref.path,
                ref.tag,
                f"chain-skipped: exclusive area '{area_name}' was skipped ({root.reason})",
                root=root,
            )
            continue
        area = mapped.name_by_path[ref.ref]
        list_name = _AREA_REF_LIST[ref.role]
        if area in lists[list_name]:
            collapses.append(_area_collapse_line(swc_name, runnable_name, list_name, area, ref.tag))
            continue
        lists[list_name].append(area)
    return (
        [CanEnterArea(area=area) for area in lists["can_enter"]],
        [RunsInsideArea(area=area) for area in lists["runs_inside"]],
        collapses,
    )


# ---------------------------------------------------------------------------
# The runnables' execution-time budgets
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EligibleBudget:
    """An execution-time requirement no skip rule refused.

    ``runnable_path`` is the ``EXECUTABLE-REF`` it times, ``runnable_name`` that
    runnable's ``SHORT-NAME``, and ``wcet_type`` the value the runnable's model field takes.
    """

    runnable_path: str
    runnable_name: str
    budget: Budget
    wcet_type: Literal["gross", "net"]
    timing: SwcTimingInfo
    constraint: TimingConstraintInfo


#: One constraint's planned outcome: a skip's reason, an eligible budget, or ``None`` for a guarantee.
_Decision = SkipReason | EligibleBudget | None


@dataclass(frozen=True)
class _PlannedTiming:
    """One ``SWC-TIMING``'s plan: the component path it targets (or why none) and each constraint's outcome."""

    timing: SwcTimingInfo
    target: str | SkipReason
    decisions: tuple[tuple[TimingConstraintInfo, _Decision], ...]


@dataclass(frozen=True)
class BudgetPlan:
    """What :func:`map_swcs` gives the runnables it builds, decided before it builds any.

    ``carried`` maps a runnable's path to the one eligible budget that times it;
    ``doubled`` holds the constraints of every runnable timed twice, none of
    which is carried.
    """

    timings: tuple[_PlannedTiming, ...]
    carried: Mapping[str, EligibleBudget]
    doubled: Mapping[str, tuple[EligibleBudget, ...]]


#: The model's ``wcet_type`` of each ``EXECUTION-TIME-TYPE`` literal (``ExecutionTimeTypeEnum``,
#: XSD R4.2.2:72146, R4.3.0:83311), the writer's spelling upper-cased.
_WCET_TYPES: dict[str, Literal["gross", "net"]] = {"GROSS": "gross", "NET": "net"}
#: A factor longer than a budget's integer, as read or normalised.
_OVER_THE_CAP = f"the maximum is larger than a budget holds ({MAX_FACTOR_DIGITS} digits of its unit)"
_GUARANTEE_REASON = (
    "a timing guarantee is the supplier's statement, not the architect's requirement: "
    "SWCraft carries requirements only -- not imported"
)


def _timing_target(
    timing: SwcTimingInfo, behaviours: Mapping[str, SwcInfo], declared: Collection[str]
) -> str | SkipReason:
    """The path of the component *timing* gives budgets to, or why the whole ``SWC-TIMING`` is skipped.

    The target is the component whose first behaviour the ``SWC-TIMING``'s
    ``BEHAVIOR-REF`` names exactly and, where a ``COMPONENT-REF`` is stated, which
    that names too. A reference to content the file does not declare is
    :attr:`SkipCategory.OUTSIDE_FILE`; every other refusal is SWCraft's own.
    """
    ref = timing.behavior_ref
    if timing.variation_point:
        return not_supported(
            "the SWC-TIMING carries a VARIATION-POINT: every budget under it is variant-conditional, and keeping "
            "the maximum without the condition would change what the budget means"
        )
    if ref is None or not ref.strip():
        return not_supported("the SWC-TIMING has no BEHAVIOR-REF, so it names no runnable a budget could be given to")
    raw = behaviours.get(ref)
    if raw is None:
        if ref not in declared:
            return SkipReason(
                f"BEHAVIOR-REF {ref!r} names a behaviour the file does not declare", SkipCategory.OUTSIDE_FILE
            )
        return _no_created_component_reason(ref)
    component = timing.component_ref
    if component is not None and component != raw.path:
        reason = (
            f"COMPONENT-REF {component!r} names another component than the one whose behaviour the SWC-TIMING "
            f"times ({raw.path})"
        )
        if component not in declared:
            return SkipReason(reason, SkipCategory.OUTSIDE_FILE)
        return not_supported(reason)
    return raw.path


def _budget_decision(
    timing: SwcTimingInfo, constraint: TimingConstraintInfo, raw: SwcInfo, declared: Collection[str]
) -> _Decision:
    """The budget an ``SWC-TIMING``'s constraint states, or why it is skipped.

    ``None`` for a guarantee, which the caller reports. The checks run in a
    fixed order: the name, the kind, a scoping member, the runnable, the type,
    the maximum and its two integers, the code.
    """
    if constraint.role == "guarantee":
        return None
    if not constraint.name.strip():
        return blank_short_name(f"{constraint.kind} has a missing or blank SHORT-NAME")
    if constraint.kind != EXECUTION_TIME_CONSTRAINT:
        return not_supported(
            f"a {constraint.kind} under TIMING-REQUIREMENTS is a timing requirement SWCraft does not carry -- only an "
            "EXECUTION-TIME-CONSTRAINT becomes a runnable's budget"
        )
    if constraint.scoping:
        return not_supported(
            f"the execution-time constraint carries {constraint.scoping[0]}: keeping the maximum without it would "
            "change what the budget means"
        )
    ref = constraint.executable_ref
    if ref is None or not ref.strip():
        return not_supported("the execution-time constraint has no EXECUTABLE-REF, so it times no runnable")
    declared_here = {runnable.path: runnable.name for runnable in raw.runnables}
    if ref not in declared_here and ref not in declared:
        return SkipReason(
            f"EXECUTABLE-REF {ref!r} names an executable entity the file does not declare", SkipCategory.OUTSIDE_FILE
        )
    if ref not in declared_here or constraint.executable_dest != "RUNNABLE-ENTITY":
        return _no_runnable_reason(timing, constraint)
    literal = constraint.execution_time_type
    if literal not in _WCET_TYPES:
        return not_supported(
            "the execution-time constraint has no EXECUTION-TIME-TYPE"
            if literal is None
            else f"EXECUTION-TIME-TYPE {literal!r} is neither GROSS nor NET"
        )
    maximum = constraint.maximum
    if maximum is None:
        return not_supported("the execution-time constraint has no MAXIMUM, and a budget is a maximum")
    if maximum.code_text is None:
        return not_supported("the MAXIMUM has no CSE-CODE")
    if maximum.cse_code is None:
        return not_supported(f"the MAXIMUM's CSE-CODE {maximum.code_text!r} is not an xsd:unsignedInt")
    if maximum.factor_text is None:
        return not_supported("the MAXIMUM has no CSE-CODE-FACTOR")
    if maximum.factor_overflow == "positive":
        return not_supported(f"the MAXIMUM's CSE-CODE-FACTOR has more digits than SWCraft reads: {_OVER_THE_CAP}")
    if maximum.cse_factor is None and maximum.factor_overflow is None:
        return not_supported(f"the MAXIMUM's CSE-CODE-FACTOR {maximum.factor_text!r} is not an AR:INTEGER")
    if maximum.cse_factor is None or maximum.cse_factor <= 0:
        return not_supported("the MAXIMUM's CSE-CODE-FACTOR is not positive, and a budget is a positive duration")
    try:
        budget = from_cse(maximum.cse_code, maximum.cse_factor)
    except CseOverTheCap as exc:
        return not_supported(f"{_OVER_THE_CAP}: {exc}")
    except CseNotABudget as exc:
        return not_supported(
            f"the maximum is written in CSE code {maximum.cse_code}, which no budget unit holds exactly: {exc}"
        )
    return EligibleBudget(ref, declared_here[ref], budget, _WCET_TYPES[literal], timing, constraint)


def _no_created_component_reason(ref: str | None) -> SkipReason:
    """The ``BEHAVIOR-REF`` names a behaviour the file declares, of no component this import creates."""
    return not_supported(f"BEHAVIOR-REF {ref!r} names no behaviour of a component this import creates")


def _no_runnable_reason(timing: SwcTimingInfo, constraint: TimingConstraintInfo) -> SkipReason:
    """The ``EXECUTABLE-REF`` names no runnable this import carries in the behaviour timed."""
    return not_supported(
        f"EXECUTABLE-REF {constraint.executable_ref!r} (DEST {constraint.executable_dest}) names no runnable this "
        f"import carries in the behaviour the SWC-TIMING times ({timing.behavior_ref})"
    )


def plan_budgets(model: ImportModel, declared: Collection[str]) -> BudgetPlan:
    """Decide every ``SWC-TIMING`` against the file alone, before :func:`map_swcs` builds a runnable.

    Two eligible requirements on one runnable -- across one or several
    ``SWC-TIMING``\\ s -- are both withheld; a guarantee never counts as the
    second. Nothing is recorded here.
    """
    behaviours = {f"{raw.path}/{raw.behavior_name}": raw for raw in model.swcs if raw.behavior_name}
    raw_by_path = {raw.path: raw for raw in model.swcs}
    timings: list[_PlannedTiming] = []
    by_runnable: dict[str, list[EligibleBudget]] = {}
    for timing in model.swc_timings:
        target = _timing_target(timing, behaviours, declared)
        decisions: list[tuple[TimingConstraintInfo, _Decision]] = []
        if isinstance(target, str):
            for constraint in timing.constraints:
                decision = _budget_decision(timing, constraint, raw_by_path[target], declared)
                decisions.append((constraint, decision))
                if isinstance(decision, EligibleBudget):
                    by_runnable.setdefault(decision.runnable_path, []).append(decision)
        timings.append(_PlannedTiming(timing, target, tuple(decisions)))
    return BudgetPlan(
        timings=tuple(timings),
        carried={path: group[0] for path, group in by_runnable.items() if len(group) == 1},
        doubled={path: tuple(group) for path, group in by_runnable.items() if len(group) > 1},
    )


def budget_records(carried: Sequence[EligibleBudget]) -> tuple[list[BudgetSource], list[Represented]]:
    """A component's carried budgets as :attr:`ImportedSwc.budget_sources` and its normalisation lines.

    A line is written for a budget carried from a CSE code other than its unit's, and for one whose
    ``CSE-CODE-FACTOR`` was spelled in hexadecimal, octal or binary, which the model writes decimal.
    """
    sources = [
        BudgetSource(
            candidate.runnable_name,
            candidate.timing.path,
            candidate.timing.name,
            candidate.constraint.path,
            candidate.constraint.name,
        )
        for candidate in carried
    ]
    normalizations = [
        Represented(
            source_path=candidate.constraint.path,
            line=(
                f"{candidate.constraint.path}: MAXIMUM CSE-CODE {maximum.cse_code} with CSE-CODE-FACTOR "
                f"{maximum.factor_radix_source or maximum.cse_factor} represented as wcet {candidate.budget.text}"
            ),
        )
        for candidate in carried
        if (maximum := candidate.constraint.maximum) is not None
        and (maximum.cse_code not in CSE_CODE.values() or maximum.factor_radix_source is not None)
    ]
    return sources, normalizations


def record_budgets(
    plan: BudgetPlan, created: Collection[str], carried_runnables: Collection[str], skip_log: SkipLog
) -> None:
    """Record the plan's skips and the lines beside each carried budget, once :func:`map_swcs` has run.

    *created* holds the paths of the components :func:`map_swcs` created and
    *carried_runnables* the paths of the runnables it built. An ``SWC-TIMING``
    whose target is no created component is skipped once, its constraints
    chained to it; a guarantee is reported and the import goes on; every other
    skip is behavioural, among them a budget whose runnable was not built and
    the two of a runnable timed twice (each naming the other). A carried
    budget's ``MINIMUM`` and traceable children are descriptive lines.

    **What this does not reach:** a component the import drops after mapping
    (``--packages``, a reserved device name) takes its runnables' budgets with
    it, and its lines about the file stay; a ``<runnable>_Budget`` longer than
    128 characters is carried as written and left to ``check-model``.
    """
    for planned in plan.timings:
        timing = planned.timing
        target = planned.target
        if isinstance(target, str) and target not in created:
            target = _no_created_component_reason(timing.behavior_ref)
        if isinstance(target, SkipReason):
            root = skip_log.record_reason(timing.path, "SWC-TIMING", target, effect=ABORT)
            for constraint in timing.constraints:
                skip_log.record_chained(
                    constraint.path,
                    constraint.kind,
                    f"chain-skipped: SWC-TIMING '{timing.name}' was skipped ({target.text})",
                    root=root,
                )
            continue
        for constraint, decision in planned.decisions:
            if decision is None:
                skip_log.record(
                    constraint.path,
                    constraint.kind,
                    _GUARANTEE_REASON,
                    category=SkipCategory.NOT_SUPPORTED,
                    effect=REPORT,
                )
                continue
            if isinstance(decision, EligibleBudget) and decision.runnable_path in plan.doubled:
                others = ", ".join(
                    other.constraint.path for other in plan.doubled[decision.runnable_path] if other is not decision
                )
                skip_log.record(
                    constraint.path,
                    constraint.kind,
                    f"runnable '{decision.runnable_name}' is given a second execution-time "
                    f"requirement ({others}): a runnable has one budget, so neither is carried",
                    category=SkipCategory.NOT_SUPPORTED,
                    effect=ABORT,
                )
                continue
            if isinstance(decision, EligibleBudget) and decision.runnable_path not in carried_runnables:
                decision = _no_runnable_reason(timing, constraint)
            if isinstance(decision, SkipReason):
                skip_log.record_reason(constraint.path, constraint.kind, decision, effect=ABORT)
                continue
            losses = list(constraint.uncarried)
            if constraint.minimum is not None:
                losses.insert(0, ("MINIMUM", "MINIMUM not carried: the model holds a budget's maximum alone"))
            for tag, reason in losses:
                skip_log.record(constraint.path, tag, reason, category=SkipCategory.NOT_SUPPORTED, effect=REPORT)


# ---------------------------------------------------------------------------
# The records that name a stub's member
# ---------------------------------------------------------------------------


def finish_stub_members(imported: ImportedSwc, unresolved: UnresolvedReferences, skip_log: SkipLog) -> ImportedSwc:
    """Keep or report every record :func:`map_swcs` held for the stub decision.

    Called once per component right after :meth:`UnresolvedReferences.mint_stubs`
    decided the stubs and their member lists. A held record whose member the
    stub lists is **kept**:

    * an event, a read, a write or a call is inserted into its runnable where
      the source put it, with its :class:`GeneratedSource`; a read, write or call
      repeating one ``(port, member)`` pair already kept is one collapse line;
      one through a port of the wrong direction gets the line a declared
      interface's construct gets;
    * a com-spec is carried as the derivation writes it: a component port's
      ``com_specs`` gains an entry for every representable attribute whose value
      differs from the derivation's, and what the derivation cannot write is a
      loss line.

    Every other held record keeps its line: an event, a read, a write or a call
    is chained to the target, its text naming the stub once the stub is
    written; a com-spec gets its not-carried line. That covers a target the stub
    decision declined, a reference deeper than one segment or under another
    path, a kind the stub's ``DEST`` does not admit, a mode-switch stub, two
    names alike but for case, and a blank or illegal segment.

    Returns *imported* with its held lists empty; the same object when nothing
    was held. The component is re-validated (``model_copy`` runs no validation).
    """
    if not imported.held_stub_records and not imported.held_stub_com_specs:
        return imported
    swc = imported.swc
    admitted: list[tuple[HeldStubRecord, str]] = []
    for held in imported.held_stub_records:
        member = unresolved.listed_member(held.target, held.kind, held.member_ref)
        if member is None:
            chain_member_line(unresolved, skip_log, held.path, held.tag, held.reason, held.target, held.once_stubbed)
            continue
        if held.misdirected is not None:
            skip_log.record(held.path, held.tag, held.misdirected, category=SkipCategory.NOT_SUPPORTED, effect=ABORT)
            continue
        admitted.append((held, member))
    lists, sources, collapses = _insert_held(imported, admitted, skip_log)

    entries_by_port: dict[str, list[PortComSpec]] = {}
    for port in imported.held_stub_com_specs:
        carried = _finish_stub_com_specs(port, unresolved, skip_log, carries_com_specs=True)
        if carried:
            entries_by_port[port.port_name] = carried

    update: dict[str, object] = {}
    if lists:
        update["runnables"] = _runnables_with(swc, lists)
    ports = [
        port.model_copy(update={"com_specs": [*port.com_specs, *entries_by_port[port.name]]})
        if port.name in entries_by_port
        else port
        for port in swc.ports
    ]
    if entries_by_port:
        update["ports"] = ports
    # An admitted implicit read against the com-specs its port now carries.
    _report_held_implicit_enable_update(admitted, ports, skip_log)
    if update:
        swc = SWComponent.model_validate(swc.model_copy(update=update).model_dump())
    return replace(
        imported,
        swc=swc,
        generated_sources=sources,
        access_collapses=collapses,
        held_stub_records=[],
        held_stub_com_specs=[],
    )


def _insert_held(
    imported: ImportedSwc, admitted: Sequence[tuple[HeldStubRecord, str]], skip_log: SkipLog
) -> tuple[dict[tuple[str, str], list[Any]], list[GeneratedSource], list[str]]:
    """Insert every *admitted* held record, built from its member name, where the source put it.

    Each entry goes in after the entries kept before it
    (``HeldStubRecord.position``), with its :class:`GeneratedSource` and every
    later source of that list shifted; a read, write or call repeating one
    ``(port, member)`` pair already admitted is one collapse line. Each entry is
    built with *skip_log*, the admitting pass's own. Returns the changed lists
    by ``(runnable, collection)``, the sources and the collapse lines.
    """
    swc = imported.swc
    runnables = {runnable.name: runnable for runnable in swc.runnables}
    lists: dict[tuple[str, str], list[Any]] = {}
    sources = list(imported.generated_sources)
    collapses = list(imported.access_collapses)
    inserted: dict[tuple[str, str], int] = {}
    kept_names: dict[tuple[str, str, str, str], str] = {}
    for held, member in admitted:
        slot = (held.runnable_name, held.collection)
        if held.collection != "events":
            key = (held.runnable_name, held.collection, held.port, member)
            first = kept_names.get(key)
            if first is not None:
                collapses.append(
                    collapse_line(
                        swc.name, held.runnable_name, held.collection, f"{held.port}.{member}", held.name, first
                    )
                )
                continue
            kept_names[key] = held.name
        entries = lists.setdefault(slot, list(getattr(runnables[held.runnable_name], held.collection)))
        index = held.position + inserted.get(slot, 0)
        entries.insert(index, held.build(member, skip_log))
        inserted[slot] = inserted.get(slot, 0) + 1
        sources = [
            replace(source, index=source.index + 1)
            if (source.runnable_name, source.collection.split(".", 1)[0]) == slot and source.index >= index
            else source
            for source in sources
        ]
        sources.append(GeneratedSource(held.runnable_name, held.collection, index, held.path, held.tag, held.name))
    return lists, sources, collapses


def _runnables_with(swc: SWComponent, lists: Mapping[tuple[str, str], list[Any]]) -> list[Runnable]:
    """*swc*'s runnables with each ``(runnable, collection)`` list of *lists* replaced."""
    return [
        runnable.model_copy(
            update={collection: entries for (name, collection), entries in lists.items() if name == runnable.name}
        )
        for runnable in swc.runnables
    ]


# ---------------------------------------------------------------------------
# The late pass's mechanics, over a component a late-resolving policy mapped
# (`UnresolvedReferences.for_component_import`)
# ---------------------------------------------------------------------------


class LateBinding(NamedTuple):
    """What :func:`bind_late_port` made of one port the target project answered.

    The bound ``port``; each com-spec naming a member the target's interface
    does not declare (``member_misses``, each a dependency verdict); and the
    port's own init values carried from a hexadecimal spelling (``init_radix``)
    or by equivalence with the element's (``init_equivalents``).
    """

    port: Port
    member_misses: tuple[ComSpecMemberMiss, ...]
    init_radix: tuple[PortInitRadix, ...]
    init_equivalents: tuple[PortInitEquivalent, ...]


def bind_late_port(
    port: Port,
    late: LatePort,
    interface: Interface,
    skip_log: SkipLog,
    *,
    port_inits: Mapping[PortInitKey, PortInitOutcome],
) -> LateBinding:
    """*port* bound to the target project's declared *interface*, its com-specs and inits judged against it.

    The port becomes what ``map_ports`` makes of a port on a mapped interface;
    what is not carried is a loss line. Every member
    is still owned by the port's own interface **path**, never by a leaf: a
    com-spec naming the member under another path is lost, not bound; one
    naming, under that path, a member the target's interface does not declare
    is a :class:`ComSpecMemberMiss`, never a line.

    *port_inits* is the late pass's decision on every com-spec init the file
    holds under the answered path, decided against the target element's type
    and keyed by ``PortInitKey``. The ``SHORT-LABEL`` line is recorded at once,
    since no later pass on this path takes the ``INIT-VALUE`` away.
    """
    p, direction = late.raw, late.direction
    gated = gated_port_inits(p, direction, interface, port_inits)
    com_specs, with_queue_length = port_com_specs(p, direction, interface, gated)
    misses: list[ComSpecMemberMiss] = []
    for block, tag, reason in com_spec_losses(p, direction, interface, carries_com_specs=True, misses=misses):
        report_com_spec_loss(p.path, block, tag, reason, skip_log)
    radix, equivalents, labels = port_init_lines(p, gated, skip_log, None, carries_com_specs=True)
    for element, key, lost in labels:
        report_port_init_label_loss(key, element, lost, skip_log)
    for missing in queued_elements_without_queue_length(p, direction, interface, with_queue_length):
        report_refused_combination(
            f"{p.path}/{COM_SPEC_BLOCK['require']}", "QUEUED-RECEIVER-COM-SPEC", missing, skip_log
        )
    return LateBinding(
        port=port.model_copy(update={"interface": interface.name, "com_specs": com_specs}),
        member_misses=tuple(misses),
        init_radix=tuple(PortInitRadix(port.name, element, line) for element, line in radix),
        init_equivalents=tuple(PortInitEquivalent(port.name, element, key) for element, key in equivalents),
    )


class UnansweredRecord(NamedTuple):
    """A held event, read, write or call the late pass found no member for.

    Everything the verdict names: the runnable, the collection the record would
    have joined, the port, the member's name (the reference's last segment),
    whether it is an operation (else a data element), and ``interface_name`` --
    the interface that answered the port, or the last segment of the path
    nothing answered (any record through a stub port is one of these). ``tag``
    is the source element's tag, so a data-received event is phrased apart from
    an operation event.
    """

    runnable_name: str
    collection: str
    port: str
    member_name: str
    is_operation: bool
    interface_name: str
    tag: str


def _unanswered(held: HeldStubRecord, interface: Interface | None) -> UnansweredRecord:
    """The :class:`UnansweredRecord` of *held*, answered by *interface* or by nothing."""
    return UnansweredRecord(
        runnable_name=held.runnable_name,
        collection=held.collection,
        port=held.port,
        member_name=held.member_ref.rpartition("/")[2],
        is_operation=held.kind == "operations",
        interface_name=interface.name if interface is not None else held.target.rpartition("/")[2],
        tag=held.tag,
    )


def record_unanswered_port(late: LatePort, skip_log: SkipLog) -> None:
    """The line of a port whose path neither tier answered and no stub could take.

    The stub decision declines a path whose occurrences disagree on ``DEST``,
    whose ``DEST`` no interface stub admits, or which is malformed or inside a
    generated root package (``UnresolvedReferences.mint_stubs``).
    """
    skip_log.record_reason(
        late.raw.path,
        late.raw.kind,
        SkipReason(
            f"unresolved reference {late.raw.interface_ref} (the file declares no interface at that path)",
            SkipCategory.OUTSIDE_FILE,
        ),
        effect=ABORT,
    )


def hold_late_stub_com_specs(late: LatePort, unresolved: UnresolvedReferences, skip_log: SkipLog) -> HeldStubComSpecs:
    """The com-specs of a late port the stub decision will decide, held and their members staged.

    Once the target has not answered the path, they are treated as on ``import
    model``'s path: each com-spec the derivation would write back stages its
    member -- the **only** source of a minted stub's member list here, since no
    behavioural record stages one under a late policy. Called before
    :meth:`UnresolvedReferences.mint_stubs`.
    """
    held = hold_stub_com_specs(late.raw, late.direction, unresolved, skip_log)
    return HeldStubComSpecs(late.port_name, late.raw, late.direction, held)


def bind_minted_stub_port(
    port: Port, held: HeldStubComSpecs, stub_name: str, unresolved: UnresolvedReferences, skip_log: SkipLog
) -> Port:
    """*port* re-pointed at the interface stub minted for its path, its held com-specs settled.

    The com-spec half of :func:`finish_stub_members`. The behavioural half is
    **not** run: every event, read, write and call through a stub port is a
    missing reference on this path, whatever the stub lists.
    """
    entries = _finish_stub_com_specs(held, unresolved, skip_log, carries_com_specs=True)
    return port.model_copy(update={"interface": stub_name, "com_specs": [*port.com_specs, *entries]})


def bind_reused_stub_port(port: Port, late: LatePort, stub: ExternalInterface, skip_log: SkipLog) -> Port:
    """*port* re-pointed at the target project's stub of the same ``external_ref``, its com-specs judged.

    The stub is **reused**: nothing is minted and it is not rewritten. Each
    com-spec is judged against the members the stub **already lists**; any
    other is a line, never a verdict and never a member added to the stub.
    What this does not reach: the stub's lists were an earlier import's
    inference, and they admit no **behaviour** through the port (every such
    record is a missing reference).
    """
    target = late.interface_path
    listed = {"operations": frozenset(stub.operations), "data_elements": frozenset(stub.data_elements)}
    entries: list[PortComSpec] = []
    seen: set[tuple[str, str]] = set()
    for shape in late.raw.com_spec_shapes:
        member = stub_member_of(shape, late.direction)
        if member is None or member in seen:
            why = F5_NOT_DERIVED if member is None else F5_REPEATED
            report_stub_com_spec(late.raw.path, shape.block_tag, shape.tag, why, skip_log)
            continue
        seen.add(member)
        kind, ref = member
        name = direct_member(target, ref)
        if name is None or name not in listed[kind]:
            report_stub_com_spec(late.raw.path, shape.block_tag, shape.tag, F5_UNLISTED, skip_log)
            continue
        losses, stated = stub_com_spec_losses(shape, late.direction, carries_com_specs=True)
        for block, tag, reason in losses:
            report_com_spec_loss(late.raw.path, block, tag, reason, skip_log)
        if stated:
            entries.append(com_spec_entry(name, stated, None))
    return port.model_copy(update={"interface": stub.name, "com_specs": [*port.com_specs, *entries]})


def admit_held_records(
    imported: ImportedSwc, interfaces_by_port: Mapping[str, Interface], skip_log: SkipLog
) -> tuple[ImportedSwc, list[UnansweredRecord]]:
    """Admit every held record whose port the target answered and whose member its interface declares.

    *interfaces_by_port* maps a port name to the interface the late pass bound.
    In the file tier's order:

    1. the interface's kind is the one the record needs -- else **unanswered**
       (a missing reference): here the interface is the project's statement,
       not the file's;
    2. the port's direction is the one the record needs -- else the record's own
       line: the direction is the file's statement about its own port;
    3. the member reference is a path whose parent is the port's interface
       **path** -- else the file tier's line: a member is never bound by its
       leaf under another interface;
    4. the interface declares the member -- else **unanswered**.

    An admitted record is inserted where the source put it; a by-value read of
    a queued element takes the ``[constr_1277]`` line. A record whose port
    nothing answered is unanswered. Returns *imported* with its held records
    spent, and the unanswered ones.
    """
    admitted: list[tuple[HeldStubRecord, str]] = []
    unanswered: list[UnansweredRecord] = []
    for held in imported.held_stub_records:
        interface = interfaces_by_port.get(held.port)
        if interface is None:
            unanswered.append(_unanswered(held, None))
            continue
        needed_kind = "client_server" if held.kind == "operations" else "sender_receiver"
        if interface.kind != needed_kind:
            unanswered.append(_unanswered(held, interface))
            continue
        if held.misdirected is not None:
            skip_log.record(held.path, held.tag, held.misdirected, category=SkipCategory.NOT_SUPPORTED, effect=ABORT)
            continue
        member_word, members = interface_members(interface)
        parent, slash, member = held.member_ref.rpartition("/")
        if not slash:
            skip_log.record(
                held.path,
                held.tag,
                not_a_path_reason(held.member_ref),
                category=SkipCategory.NOT_SUPPORTED,
                effect=ABORT,
            )
            continue
        if parent != held.target:
            skip_log.record(
                held.path,
                held.tag,
                not_a_member_reason(held.member_ref, f"a {member_word}", held.port, interface.name),
                category=SkipCategory.NOT_SUPPORTED,
                effect=ABORT,
            )
            continue
        if member not in members:
            unanswered.append(_unanswered(held, interface))
            continue
        admitted.append((held, member))
        if held.by_value and queued_element(interface, member):
            report_refused_combination(
                held.path, held.tag, queued_read_by_value_reason(held.tag, member, held.port), skip_log
            )
        if held.implicit_read and queued_element(interface, member):
            report_refused_combination(held.path, held.tag, queued_implicit_read_reason(member, held.port), skip_log)
    _report_held_implicit_enable_update(admitted, imported.swc.ports, skip_log)
    lists, sources, collapses = _insert_held(imported, admitted, skip_log)
    swc = imported.swc
    if lists:
        # No validation here: the late pass validates the component once, after its last change.
        swc = swc.model_copy(update={"runnables": _runnables_with(swc, lists)})
    return (
        replace(imported, swc=swc, generated_sources=sources, access_collapses=collapses, held_stub_records=[]),
        unanswered,
    )


def finish_stub_port_com_specs(
    held: Sequence[HeldStubComSpecs], unresolved: UnresolvedReferences, skip_log: SkipLog
) -> None:
    """:func:`finish_stub_members`' com-spec half for a composition's boundary ports.

    A composition's port carries no ``com_specs`` entry, so a com-spec naming a
    listed member is carried by equivalence only: every value other than the
    derivation's silent one is a loss line.
    """
    for port in held:
        _finish_stub_com_specs(port, unresolved, skip_log, carries_com_specs=False)


def _finish_stub_com_specs(
    port: HeldStubComSpecs, unresolved: UnresolvedReferences, skip_log: SkipLog, *, carries_com_specs: bool
) -> list[PortComSpec]:
    """Carry or report each held com-spec of one port; the ``com_specs`` entries a component port gains."""
    entries: list[PortComSpec] = []
    target = port.interface_path
    for held in port.held:
        member = unresolved.listed_member(target, held.kind, held.member_ref)
        if member is None:
            report_stub_com_spec(port.raw.path, held.shape.block_tag, held.shape.tag, F5_UNLISTED, skip_log)
            continue
        losses, stated = stub_com_spec_losses(held.shape, port.direction, carries_com_specs=carries_com_specs)
        for block, tag, reason in losses:
            report_com_spec_loss(port.raw.path, block, tag, reason, skip_log)
        if stated:
            entries.append(com_spec_entry(member, stated, None))
    return entries


# ---------------------------------------------------------------------------
# The names the source states
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _NameCandidate:
    """One source name that differs from the derived one: where the report keys it, and the two names."""

    key: str
    source: str
    derived: str


def _written_as(noun: str, derived: str) -> str:
    """The holder phrase of a derived name another element keeps."""
    return f"the {noun} SWCraft writes as '{derived}'"


def _settle_scope(candidates: Sequence[_NameCandidate], reserved: dict[str, str], noun: str) -> dict[int, str]:
    """Which *candidates* one AUTOSAR name scope declines, by index, each with the holder it would collide with.

    *reserved* maps the :func:`~swcraft_tools.identifier.short_name_key` of every
    name that stays in the scope to the phrase naming its holder; it grows by
    the derived name of every declined candidate. ``[constr_2508]``: a
    ``SHORT-NAME`` is unique ignoring case in its scope. Every group of
    candidates the source names alike is declined whole; then a candidate equal
    to a reserved name is declined and its derived name reserved, repeated until
    none is declined (declining restores a derived name that may collide).
    Declining only grows the reserved set, so the result is the least fixpoint,
    independent of order. A swap of two derived names is no collision.
    """
    declined: dict[int, str] = {}
    groups: dict[str, list[int]] = {}
    for index, candidate in enumerate(candidates):
        groups.setdefault(short_name_key(candidate.source), []).append(index)
    for members in groups.values():
        if len(members) < 2:
            continue
        for index in members:
            other = next(candidates[i].source for i in members if i != index)
            declined[index] = f"another {noun} the source gives the same name ('{other}', ignoring case)"
    for index in declined:
        reserved.setdefault(short_name_key(candidates[index].derived), _written_as(noun, candidates[index].derived))
    while True:
        changed = False
        for index, candidate in enumerate(candidates):
            if index in declined:
                continue
            holder = reserved.get(short_name_key(candidate.source))
            if holder is None:
                continue
            declined[index] = holder
            reserved.setdefault(short_name_key(candidate.derived), _written_as(noun, candidate.derived))
            changed = True
        if not changed:
            return declined


def access_slots(runnable: Runnable) -> list[tuple[str, int]]:
    """``(collection, index)`` of every access entry of *runnable*, in :func:`emitted_access_names` order.

    ``reads``, ``writes``, ``calls``, ``reads_variables``, ``writes_variables``,
    each list in its own order; the settling pass and the report pair a source
    with an entry by these slots. The variable accesses share the runnable's
    name space with the port accesses, so they are one scope's slots.
    """
    return [
        *(("reads", index) for index in range(len(runnable.reads))),
        *(("writes", index) for index in range(len(runnable.writes))),
        *(("calls", index) for index in range(len(runnable.calls))),
        *(("reads_variables", index) for index in range(len(runnable.reads_variables))),
        *(("writes_variables", index) for index in range(len(runnable.writes_variables))),
    ]


def result_slots(runnable: Runnable) -> list[tuple[str, int]]:
    """``(collection, index)`` of every result point of *runnable*.

    In ``validator.result_point_entries``' order -- one per ``poll: true`` call,
    as ``calls.result``, then one per ``call_returned`` event, as
    ``events.result`` -- so it pairs slot for slot with
    ``validator.emitted_result_point_names``. A result point shares its
    runnable's access point name space.
    """
    return [
        *(("calls.result", index) for index, call in enumerate(runnable.calls) if call.poll),
        *(
            ("events.result", index)
            for index, event in enumerate(runnable.events)
            if isinstance(event, CallReturnedEvent)
        ),
    ]


def emitted_access_names(runnable: Runnable) -> list[str]:
    """The ``SHORT-NAME`` every access entry of *runnable* is written with, slot for slot of :func:`access_slots`."""
    return [*emitted_access_point_names(runnable), *emitted_variable_access_names(runnable)]


@dataclass(frozen=True)
class _SettleScope:
    """What every name scope of one component shares while :func:`settle_stated_names` settles it.

    Attributes:
        sources: The component's generated sources, by ``(runnable, collection, index)``.
        why_not: The clause saying why each source name was not stated, by path;
            the one dict of the whole pass, filled in place.
    """

    sources: Mapping[tuple[str, str, int], GeneratedSource]
    why_not: dict[str, str]


def _settle(
    slots: Sequence[tuple[str, str, int]],
    derived_names: Sequence[str],
    scope: _SettleScope,
    reserved: dict[str, str],
    noun: str,
) -> dict[tuple[str, str, int], str]:
    """The names one scope states, by slot: each slot's source name where it is a candidate and is not declined.

    A slot is ``(runnable, collection, index)``; *derived_names* its derived name,
    slot for slot, and its source is looked up in the *scope*'s ``sources``. A slot
    whose source name is no candidate (:func:`_stated_name`) keeps its derived name,
    which joins *reserved*; the candidates are settled by :func:`_settle_scope`, and
    each declined one's clause joins the scope's ``why_not``.
    """
    candidates: list[_NameCandidate] = []
    slot_of: list[tuple[str, str, int]] = []
    for slot, derived in zip(slots, derived_names, strict=True):
        source = scope.sources.get(slot)
        if source is not None and _stated_name(source.name, derived, source.path, scope.why_not):
            candidates.append(_NameCandidate(source.path, source.name, derived))
            slot_of.append(slot)
        else:
            reserved.setdefault(short_name_key(derived), _written_as(noun, derived))
    declined = _settle_scope(candidates, reserved, noun)
    names: dict[tuple[str, str, int], str] = {}
    for position, candidate in enumerate(candidates):
        if position in declined:
            scope.why_not[candidate.key] = f"because the source's name would collide with {declined[position]}"
        else:
            names[slot_of[position]] = candidate.source
    return names


def _stated_name(source: str, derived: str, key: str, why_not: dict[str, str]) -> bool:
    """Whether *source* is a candidate: an identifier unequal to *derived* (*why_not* gets an inadmissible one)."""
    if source == derived:
        return False
    reason = check_identifier(source)
    if reason is not None:
        why_not[key] = f"because the source's name is not a legal AUTOSAR Identifier (a name {reason})"
        return False
    return True


def settle_stated_names(model: ImportModel, swcs: Sequence[ImportedSwc]) -> tuple[list[ImportedSwc], dict[str, str]]:
    """State the source's name of every behaviour, event and access point where it differs from the derived one.

    Run once over the **final** model -- after the external stubs are minted
    and the reserved names reconciled, which can rename a component and so its
    derived behaviour name -- right before the report's generated-name lines
    (:func:`~swcraft_tools.arxml_import.report.generated_name_losses`). The
    mapped components state no name yet, so the validator's emitted-name
    functions answer the derived names.

    A source name equal to the derived one is not stated. Otherwise it is stated unless:

    * it is not a legal AUTOSAR identifier of at most 128 characters
      (admissibility first, the ``symbol`` precedent); or
    * it would collide, ignoring case (``[constr_2508]``), in its scope -- the
      behaviour's events and runnables, a runnable's access points, the
      component's ports for the behaviour -- with a runnable's or a port's name,
      the derived name of an element that states none, or another candidate
      (:func:`_settle_scope`).

    Returns the components, each with the names it now states, and, keyed by the
    path the report names it at, the clause saying why each source name was not
    stated, so an import never hands ``check-model`` a name finding it made
    itself. An external stub component and a component the reader does not hold
    are returned as they are. What this does not reach: an element the import
    does not carry has no name to state.
    """

    def derived_result_point_names(runnable: Runnable) -> list[str]:
        """``Result_{port}_{operation}`` for each result point, slot for slot of :func:`result_slots`.

        The derived name whatever the entry states: this pass decides whether the
        mapper's stated result name stays.
        """
        return [
            derived_result_point_name(port, operation)
            for _claim, port, operation, _stated in result_point_entries(runnable)
        ]

    raw_by_path = {raw.path: raw for raw in model.swcs}
    why_not: dict[str, str] = {}
    settled: list[ImportedSwc] = []
    for imported in swcs:
        raw = raw_by_path.get(imported.path)
        if imported.swc.external or raw is None:
            settled.append(imported)
            continue
        swc = imported.swc

        # The behaviour, in the component's scope with its ports: one candidate, so a lookup.
        behavior_name: str | None = None
        if raw.behavior_name is not None:
            key = f"{raw.path}/{raw.behavior_name}"
            if _stated_name(raw.behavior_name, emitted_behavior_name(swc), key, why_not):
                ports = {short_name_key(port.name): f"port '{port.name}'" for port in swc.ports}
                holder = ports.get(short_name_key(raw.behavior_name))
                if holder is not None:
                    why_not[key] = f"because the source's name would collide with {holder}"
                else:
                    behavior_name = raw.behavior_name

        sources = {(s.runnable_name, s.collection, s.index): s for s in imported.generated_sources}
        scope = _SettleScope(sources, why_not)

        # The events, in the behaviour's scope with the runnables.
        event_names = _settle(
            [(runnable.name, "events", index) for runnable in swc.runnables for index in range(len(runnable.events))],
            derived_event_names(swc),
            scope,
            {short_name_key(runnable.name): f"runnable '{runnable.name}'" for runnable in swc.runnables},
            "event",
        )

        # The access points, each runnable its own scope, shared with its result points.
        access_names: dict[tuple[str, str, int], str] = {}
        for runnable in swc.runnables:
            access_names.update(
                _settle(
                    [
                        (runnable.name, collection, index)
                        for collection, index in [*access_slots(runnable), *result_slots(runnable)]
                    ],
                    [*emitted_access_names(runnable), *derived_result_point_names(runnable)],
                    scope,
                    {},
                    "access point",
                )
            )

        # Every result slot, whose name the mapper stated at construction.
        result_slot_keys = {
            (runnable.name, collection, index)
            for runnable in swc.runnables
            for collection, index in result_slots(runnable)
        }
        if behavior_name is None and not event_names and not access_names and not result_slot_keys:
            settled.append(imported)
            continue

        def stated(runnable: Runnable, collection: str, index: int) -> dict[str, str | None]:
            """The names one entry states: its own ``name``, and its result point's."""
            update: dict[str, str | None] = {}
            names = event_names if collection == "events" else access_names
            if (runnable.name, collection, index) in names:
                update["name"] = names[(runnable.name, collection, index)]
            if (runnable.name, f"{collection}.result", index) in result_slot_keys:
                # The name the mapper stated stays where the scope admits it; otherwise it is withdrawn.
                update["result"] = access_names.get((runnable.name, f"{collection}.result", index))
            return update

        runnables = [
            runnable.model_copy(
                update={
                    "events": [
                        event.model_copy(update=update) if (update := stated(runnable, "events", index)) else event
                        for index, event in enumerate(runnable.events)
                    ],
                    **{
                        collection: [
                            entry.model_copy(update=update)
                            if (update := stated(runnable, collection, index))
                            else entry
                            for index, entry in enumerate(entries)
                        ]
                        for collection, entries in (
                            ("reads", runnable.reads),
                            ("writes", runnable.writes),
                            ("calls", runnable.calls),
                            ("reads_variables", runnable.reads_variables),
                            ("writes_variables", runnable.writes_variables),
                        )
                    },
                }
            )
            for runnable in swc.runnables
        ]
        swc_update: dict[str, object] = {"runnables": runnables}
        if behavior_name is not None:
            swc_update["behavior_name"] = behavior_name
        # `model_copy` runs no validator.
        settled.append(
            replace(imported, swc=SWComponent.model_validate(swc.model_copy(update=swc_update).model_dump()))
        )
    return settled, why_not


# ---------------------------------------------------------------------------
# The reasons both tiers state, built in one place each, so a reword at one
# site never splits the file tier from the late pass.
# ---------------------------------------------------------------------------


def not_a_path_reason(member_ref: str) -> str:
    """The line of a member reference that is no AUTOSAR path."""
    return f"unresolved reference {member_ref} (not an AUTOSAR path)"


def not_a_member_reason(member_ref: str, member_phrase: str, port_name: str, interface_name: str) -> str:
    """The line of a member reference not under its port's interface, or naming a member it lacks.

    *member_phrase* is what the member is called, with its article (*an operation*).
    """
    return (
        f"unresolved reference {member_ref} (not {member_phrase} of port '{port_name}'s interface '{interface_name}')"
    )


def queued_read_by_value_reason(tag: str, member: str, port_name: str) -> SkipReason:
    """``[constr_1277]``'s line: a by-value read of a queued data element, imported as stated."""
    return SkipReason(
        f"{tag} reads queued data element '{member}' through port '{port_name}' by value; "
        "the read is imported as the file states it, and the model is one check-model refuses "
        "(rule:swc.access.queued-read-by-value)",
        SkipCategory.EXPORT_DEFECT,
        StandardRule.NO_QUEUED_RECEIVE_BY_VALUE,
    )


def late_member_miss(
    parent_path: str,
    raw_port: SwcPortInfo,
    member: str,
    members: Collection[str],
    unresolved: UnresolvedReferences | None,
) -> bool:
    """Whether a member reference is the file tier's missing reference, a late-pass verdict.

    Under a late-resolving policy only, and only for a reference under the
    port's own interface path whose member the file's interface lacks; any
    other shape keeps the mapper's refusal.
    """
    return (
        parent_path == raw_port.interface_ref
        and member not in members
        and unresolved is not None
        and unresolved.resolves_late
    )


# ---------------------------------------------------------------------------
# The data-received event.
# ---------------------------------------------------------------------------

#: The event kinds whose disabled modes the model carries; every other gets a line.
DISABLED_MODE_EVENT_KINDS = frozenset({"TIMING-EVENT", "DATA-RECEIVED-EVENT"})
#: The one ``DEST`` of a context port a data-received event binds: the abstract
#: kind the enumeration also admits is no port prototype a component declares.
_ABSTRACT_REQUIRED_PORT_DEST = "ABSTRACT-REQUIRED-PORT-PROTOTYPE"


def map_data_event(
    scope: ComponentScope,
    event: SwcEventInfo,
    *,
    runnable_name: str,
    position: int,
) -> DataEvent | None:
    """Bind one ``DATA-RECEIVED-EVENT`` by exact path, or skip it with a reason.

    :func:`map_operation_event`'s twin. Both halves of the ``DATA-IREF`` must be
    there; the context port's ``DEST`` must not be the abstract
    ``ABSTRACT-REQUIRED-PORT-PROTOTYPE``; the ``CONTEXT-R-PORT-REF`` must be the
    exact path of one of **this** component's ports that ``map_ports`` kept
    (else a chain-skip carrying the port's own reason). Then, in
    :func:`validator.data_event_records`' order:

    1. the port is a require port -- decided before the interface, so an event
       through a provide port lists no member on a stub;
    2. the port's interface is one this export declares; if the kept path may
       become an external interface stub, the element is staged and the event
       appended to the *scope*'s ``held`` at *runnable_name*'s *position*;
    3. the interface is sender/receiver;
    4. ``TARGET-DATA-ELEMENT-REF`` is *the port's interface path* + the name of a
       data element that interface declares -- never a bare name. Under a
       late-resolving policy a reference naming an element the port's own
       interface lacks is appended to the *scope*'s ``misses`` rather than refused.

    The disabled modes are read only once the event is kept, so a skipped
    event's modes take no second line. **Not decided here**, as ``check-model``
    leaves it silent: an event beside another kind, one repeated on a runnable,
    one on an element its runnable does not read, and the queued-split case of
    ``[SWS_Rte_07403]`` -- each imported as the file states it.
    """
    if not event.context_r_port_ref:
        scope.skip_log.record(
            event.path,
            event.kind,
            "data-received event has no CONTEXT-R-PORT-REF in a DATA-IREF",
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )
        return None
    if not event.target_data_element_ref:
        scope.skip_log.record(
            event.path,
            event.kind,
            "data-received event has no TARGET-DATA-ELEMENT-REF in a DATA-IREF",
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )
        return None
    if event.context_r_port_dest == _ABSTRACT_REQUIRED_PORT_DEST:
        scope.skip_log.record(
            event.path,
            event.kind,
            f"data-received event names its context port with DEST {_ABSTRACT_REQUIRED_PORT_DEST}, which no "
            "concrete port prototype is (a data-received event needs an R-PORT-PROTOTYPE)",
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )
        return None
    outcome = scope.port_by_path.get(event.context_r_port_ref)
    if outcome is None:
        undeclared = undeclared_port_reason(
            "data-received event",
            event.context_r_port_ref,
            swc_name=scope.swc_name,
            swc_path=scope.swc_path,
            declared=scope.declared,
        )
        scope.skip_log.record_reason(event.path, event.kind, undeclared, effect="abort")
        return None
    raw_port, port = outcome.raw, outcome.port
    if port is None:
        root = outcome.skip_entry
        scope.skip_log.record_chained(
            event.path,
            event.kind,
            f"chain-skipped: port '{raw_port.name}' was skipped ({root.reason})",
            root=root,
        )
        return None
    if port.direction != "require":
        scope.skip_log.record(
            event.path,
            event.kind,
            f"data-received event through {port.direction} port '{port.name}' "
            "(a data-received event needs a require port)",
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )
        return None
    build = partial(_build_data_event, port=port.name, event=event, port_by_path=scope.port_by_path)
    interface = required(port.interface, KEPT_INTERFACE)
    iface = scope.interface_by_name.get(interface)
    if iface is None:
        reason = (
            f"data-received event through port '{port.name}' whose interface reference {interface} "
            "is not declared by this export"
        )
        stub_port, target_ref = port, event.target_data_element_ref  # the narrowed values the closure binds

        def once_stubbed(stub: str, port: Port = stub_port, ref: str = target_ref) -> str:
            return (
                f"data-received event through port '{port.name}' whose interface is the external interface stub "
                f"'{stub}' ({port.interface}): {unlisted_member_clause(ref)}"
            )

        if scope.unresolved is None:
            scope.skip_log.record(event.path, event.kind, reason, category=SkipCategory.NOT_SUPPORTED, effect="abort")
        elif scope.unresolved.cause(interface) == CAUSE_ABSENT:
            # Under a late-resolving policy nothing behavioural lists a member, as for the access entries.
            if not scope.unresolved.resolves_late:
                scope.unresolved.stage_member(
                    interface,
                    kind="data_elements",
                    member_ref=event.target_data_element_ref,
                    port_path=raw_port.path,
                )
            scope.held.append(
                HeldStubRecord(
                    target=interface,
                    kind="data_elements",
                    member_ref=event.target_data_element_ref,
                    runnable_name=runnable_name,
                    collection="events",
                    position=position,
                    port=port.name,
                    build=build,
                    path=event.path,
                    tag=event.kind,
                    name=event.name,
                    misdirected=None,
                    reason=reason,
                    once_stubbed=once_stubbed,
                )
            )
        else:
            chain_member_line(scope.unresolved, scope.skip_log, event.path, event.kind, reason, interface, once_stubbed)
        return None
    if iface.kind != "sender_receiver":
        scope.skip_log.record(
            event.path,
            event.kind,
            f"data-received event through port '{port.name}' whose interface '{iface.name}' is "
            f"{INTERFACE_KIND_PROSE[iface.kind]} (a data-received event needs a "
            f"{INTERFACE_KIND_PROSE['sender_receiver']} interface)",
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )
        return None
    _member_word, elements = interface_members(iface)
    parent_path, slash, element = event.target_data_element_ref.rpartition("/")
    if not slash:
        scope.skip_log.record(
            event.path,
            event.kind,
            not_a_path_reason(event.target_data_element_ref),
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )
        return None
    if late_member_miss(parent_path, raw_port, element, elements, scope.unresolved):
        scope.misses.append(
            UnansweredRecord(
                runnable_name=runnable_name,
                collection="events",
                port=port.name,
                member_name=element,
                is_operation=False,
                interface_name=iface.name,
                tag=event.kind,
            )
        )
        return None
    if parent_path != raw_port.interface_ref or element not in elements:
        scope.skip_log.record(
            event.path,
            event.kind,
            not_a_member_reason(event.target_data_element_ref, "a data element", port.name, iface.name),
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )
        return None
    return build(element, scope.skip_log)


def _build_data_event(
    member: str, skip_log: SkipLog, *, port: str, event: SwcEventInfo, port_by_path: dict[str, PortOutcome]
) -> DataEvent:
    """A data-received event, built from its listed *member* -- at once, or once a stub lists it.

    Its disabled modes are read only here, so an event skipped before it is built
    takes no line for them; their lines go to *skip_log*, the building pass's log.
    """
    return DataEvent(
        type="data",
        port=port,
        element=member,
        disabled_modes=disabled_modes(event, port_by_path, skip_log),
        uuid=event.uuid,
    )


# ---------------------------------------------------------------------------
# Implicit access, asynchronous calls, their result points and returns events.
# ---------------------------------------------------------------------------

RETURNS_EVENT = "ASYNCHRONOUS-SERVER-CALL-RETURNS-EVENT"


def queued_implicit_read_reason(member: str, port_name: str) -> SkipReason:
    """``[constr_2020]``'s line: an implicit read of a queued data element, imported as stated."""
    return SkipReason(
        f"an implicit read (DATA-READ-ACCESSS) of queued data element '{member}' through port '{port_name}'; "
        "the read is imported as the file states it, and the model is one check-model refuses "
        "(rule:swc.access.queued-implicit-read)",
        SkipCategory.EXPORT_DEFECT,
        StandardRule.NO_QUEUED_IMPLICIT_READ,
    )


def implicit_read_enable_update_reason(member: str, port_name: str) -> SkipReason:
    """``[constr_1103]``'s line: an implicit read of an element whose port's com-spec states ``enableUpdate``."""
    return SkipReason(
        f"an implicit read (DATA-READ-ACCESSS) of data element '{member}' through port '{port_name}', whose "
        "com-spec states ENABLE-UPDATE true for it; the read is imported as the file states it, and the model "
        "is one check-model refuses (rule:swc.access.implicit-read-enable-update)",
        SkipCategory.EXPORT_DEFECT,
        StandardRule.NO_ENABLE_UPDATE_FOR_AN_IMPLICIT_READ,
    )


def _report_held_implicit_enable_update(
    admitted: Sequence[tuple[HeldStubRecord, str]], ports: Sequence[Port], skip_log: SkipLog
) -> None:
    """``[constr_1103]``'s line for each admitted implicit read whose port's com-spec states ``enable_update``.

    The held twin of the kept read's check: the read is admitted as the file
    states it and ``check-model`` refuses it
    (``rule:swc.access.implicit-read-enable-update``). A second admitted read of
    one ``(port, element)`` in one runnable collapses into the first, so it
    takes no line here.
    """
    by_name = {port.name: port for port in ports}
    seen: set[tuple[str, str, str, str]] = set()
    for held, member in admitted:
        key = (held.runnable_name, held.collection, held.port, member)
        if key in seen:
            continue
        seen.add(key)
        port = by_name.get(held.port)
        if not held.implicit_read or port is None:
            continue
        if any(entry.data_element == member and entry.enable_update is True for entry in port.com_specs):
            report_refused_combination(
                held.path, held.tag, implicit_read_enable_update_reason(member, held.port), skip_log
            )
