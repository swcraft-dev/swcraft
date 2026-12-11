"""A component port's mapping: its interface, its com-specs, their gates and losses, and its own init values.

The port records (:class:`PortOutcome`, :class:`LatePort`, the held stub com-specs and the init lines), the
port API options and disabled modes, :func:`map_ports` and the port's verdict. ``swc_mapping`` imports it;
it imports nothing of ``swc_mapping``.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, NamedTuple

from pydantic import ValidationError

from swcraft_tools.arxml_import.merge import (
    COM_SPEC_KIND_FIELDS,
    FILTER_COM_SPEC_KIND,
    LAYER_IMPLEMENTATION_TYPES,
    chained_reason,
    com_spec_values,
    read_com_spec_children,
    silent_values_without_place,
    unread_com_spec_children,
)
from swcraft_tools.arxml_import.registry import (
    CarriedValueLine,
    PortInitKey,
    PortInitOutcome,
    init_radix_line,
)
from swcraft_tools.arxml_import.unresolved import (
    CAUSE_ABSENT,
    UnresolvedReferences,
    UnresolvedReferrer,
)
from swcraft_tools.arxml_reader import (
    ABORT,
    MAPPED_PORT_KINDS,
    REPORT,
    ComSpecInfo,
    DataElementComSpecInfo,
    DisabledModeInfo,
    PortApiOptionInfo,
    SkipCategory,
    SkipEffect,
    SkipEntry,
    SkipLog,
    SkipReason,
    StandardRule,
    SwcEventInfo,
    SwcInfo,
    SwcPortInfo,
    blank_short_name,
    duplicate_name_reason,
    not_supported,
    parse_int_literal,
)
from swcraft_tools.guarantee import required
from swcraft_tools.schema import (
    CSInterface,
    DisabledMode,
    Interface,
    Port,
    PortComSpec,
    SRInterface,
)
from swcraft_tools.writer.arxml_generation import (
    COM_SPEC_SILENT_VALUES,
    SERVER_QUEUE_LENGTH,
)


@dataclass(frozen=True)
class LatePort:
    """One kept port whose interface the file declares nowhere, decided after the target is read.

    ``raw`` is the source port, whose ``interface_ref`` is the path the late pass
    answers; ``direction`` the port's, as mapped.
    """

    port_name: str
    raw: SwcPortInfo
    direction: str

    @property
    def interface_path(self) -> str:
        """The interface path the late pass answers (the source's ``interface_ref``, blank when absent)."""
        return self.raw.interface_ref or ""


class HeldComSpec(NamedTuple):
    """One com-spec of a kept port on a target that may become an interface stub, held for its decision."""

    shape: ComSpecInfo
    #: The stub list the member would join: ``operations`` or ``data_elements``.
    kind: str
    member_ref: str


@dataclass(frozen=True)
class HeldStubComSpecs:
    """The com-specs of one kept port on a target that may become an interface stub, each naming a member.

    ``held`` is one :class:`HeldComSpec` per com-spec the derivation would write
    back for a listed member -- a server com-spec on a provide port, a client
    com-spec on a require port, a non-queued sender or receiver com-spec in its
    side's block, each the first naming its member. Every other com-spec of the
    port got its loss line while it was mapped.
    """

    port_name: str
    raw: SwcPortInfo
    direction: str
    held: tuple[HeldComSpec, ...]

    @property
    def interface_path(self) -> str:
        """The port's interface path (the source's ``interface_ref``, blank when absent)."""
        return self.raw.interface_ref or ""


class PortInitLabels(NamedTuple):
    """One held ``SHORT-LABEL`` line of a kept port's own init value."""

    port_name: str
    data_element_name: str
    key: str
    lost: int


class PortInitRadix(NamedTuple):
    """The radix line of one own init value a kept port carries from a hexadecimal spelling."""

    port_name: str
    data_element_name: str
    line: str


class PortInitEquivalent(NamedTuple):
    """One own init value a kept port carries by equivalence with its element's, at its report key."""

    port_name: str
    data_element_name: str
    key: str


PR_PORT_SKIP_REASON = (
    "PR (combined provide+require) ports have no SWCraft equivalent (Port.direction is provide|require only)"
)
"""The skip reason for a PR-PORT-PROTOTYPE, shared by component and composition boundary ports."""

_PORT_WITHOUT_INTERFACE_REASON = (
    "port has no interface reference -- the standard lets a file leave it out (partial information), "
    "and SWCraft cannot import a port without an interface"
)
"""The skip reason for a port with no ``PROVIDED-``/``REQUIRED-INTERFACE-TREF``.

The standardized schema does not enforce the reference's minimum multiplicity,
so a file may leave it out to carry partial information (``[TPS_GST_00057]``,
GST R4.2.2 :1331, R4.3.0 :1408) and breaks no rule by doing so; SWCraft's
``Port`` cannot be imported without one."""


@dataclass(frozen=True)
class PortOutcome:
    """What became of one raw port: the `Port` `map_ports` kept, or the skip entry it recorded (exactly one is set).

    Indexed by the port's full path, which is what an access's PORT-REF holds.
    The skip entry, not its text, is kept so an access or event chained behind
    the port inherits its category and rule (`SkipLog.record_chained`).
    """

    raw: SwcPortInfo
    port: Port | None
    skip: SkipEntry | None
    #: ``(element, radix line)`` per own init value carried from a hexadecimal spelling.
    init_radix: tuple[tuple[str, str], ...] = ()
    #: ``(element, report key)`` per own init value carried by equivalence with its element's.
    init_equivalents: tuple[tuple[str, str], ...] = ()
    #: ``(element, report key, labels lost)`` per held ``SHORT-LABEL`` line.
    init_labels: tuple[tuple[str, str, int], ...] = ()
    #: The com-specs held for the stub decision, on a target that may become an interface stub.
    held_com_specs: tuple[HeldComSpec, ...] = ()
    #: The port is kept on a path a late-resolving policy decides after the target is read.
    late: bool = False
    #: Each com-spec naming a member its own interface does not declare, under a late-resolving policy.
    member_misses: tuple[ComSpecMemberMiss, ...] = ()

    @property
    def skip_entry(self) -> SkipEntry:
        """The skip entry of a port `map_ports` did not keep: the root an access or event behind it chains to."""
        if self.skip is None:
            raise RuntimeError(f"port {self.raw.path} was neither mapped nor skipped")
        return self.skip


def server_queue_length_losses(
    swc_name: str, port_by_path: dict[str, PortOutcome]
) -> list[tuple[tuple[str, str], str]]:
    """One ``(report key, line)`` per kept provide port's ``SERVER-COM-SPEC`` whose queue length is not 1.

    The writer emits every server com-spec with ``QUEUE-LENGTH`` 1
    (``SERVER_QUEUE_LENGTH``), so another value is not carried; the line is not
    a skip entry, because nothing of the model is dropped. ``0x1`` reads as 1;
    an unreadable value is reported as spelled; an **absent** ``QUEUE-LENGTH`` is
    not, as the export states nothing to lose. Only kept ports are read, in
    declaration order. The key is ``({port}/PROVIDED-COM-SPECS, QUEUE-LENGTH)``.
    """
    lines: list[tuple[tuple[str, str], str]] = []
    for outcome in port_by_path.values():
        if outcome.port is None or outcome.port.direction != "provide":
            continue
        for spec in outcome.raw.server_com_specs:
            if spec.queue_length is None:
                continue
            if parse_int_literal(spec.queue_length, grammar="positive-integer") == SERVER_QUEUE_LENGTH:
                continue
            operation = (spec.operation_ref or "").rsplit("/", 1)[-1] or "<no OPERATION-REF>"
            lines.append(
                (
                    (f"{outcome.raw.path}/PROVIDED-COM-SPECS", "QUEUE-LENGTH"),
                    f"{swc_name}/{outcome.port.name}: SERVER-COM-SPEC of operation '{operation}' declares "
                    f"QUEUE-LENGTH {spec.queue_length}",
                )
            )
    return lines


#: ``(direction, queued) -> (the one com-spec tag, its fields)``. The fields per
#: kind are ``merge.COM_SPEC_KIND_FIELDS`` (Tables 4.60--4.62 and 4.67 of SWCT R4.2.2).
_COM_SPEC_KINDS: dict[tuple[str, bool], tuple[str, frozenset[str]]] = {
    (direction, queued): (tag, COM_SPEC_KIND_FIELDS[tag])
    for (direction, queued), tag in {
        ("provide", False): "NONQUEUED-SENDER-COM-SPEC",
        ("provide", True): "QUEUED-SENDER-COM-SPEC",
        ("require", False): "NONQUEUED-RECEIVER-COM-SPEC",
        ("require", True): "QUEUED-RECEIVER-COM-SPEC",
    }.items()
}


COM_SPEC_BLOCK = {"provide": "PROVIDED-COM-SPECS", "require": "REQUIRED-COM-SPECS"}

_NO_DATA_ELEMENT = "it names no data element of the port's interface"
_GATE_PAIR = "_gate_data_com_spec gives an element and its fields with no reason"
KEPT_INTERFACE = "map_ports sets every kept port's interface"


def _gate_data_com_spec(
    p: SwcPortInfo, direction: str, elements: Mapping[str, Any], spec: DataElementComSpecInfo, seen: set[str]
) -> tuple[Any, frozenset[str], None] | tuple[None, None, str]:
    """Whether *spec* is the com-spec the writer writes back for one data element of the port's interface.

    ``(element, fields, None)`` when it is -- the element and the attributes its
    com-spec kind has a place for -- and ``(None, None, why)`` when it is not.
    Both :func:`port_com_specs` and :func:`com_spec_losses` ask it, so a value
    is carried exactly when no whole-com-spec line is written for it:

    1. it sits in the block of the port's own side (no ``block_tag`` counts as there);
    2. its ``DATA-ELEMENT-REF`` names a data element of the port's interface, by
       the port's own interface path;
    3. it is the first such com-spec naming that element -- *seen* (one per
       port) takes the element before the kind is asked, so a later com-spec
       for an element whose first was of the wrong kind is a second one;
    4. its kind is the one the port's side and the element's policy call for
       (``[TPS_SWCT_01219]``: a queued element takes the ``QUEUED-*`` kinds).
    """
    if spec.block_tag and spec.block_tag != COM_SPEC_BLOCK[direction]:
        return None, None, f"it sits in {spec.block_tag} of a {direction} port"
    parent, slash, element_name = (spec.data_element_ref or "").rpartition("/")
    element = elements.get(element_name) if slash and parent == p.interface_ref else None
    if element is None:
        return None, None, _NO_DATA_ELEMENT
    if element_name in seen:
        return None, None, "it is a second com-spec for one data element"
    seen.add(element_name)
    expected, fields = _COM_SPEC_KINDS[(direction, element.sw_impl_policy == "queued")]
    if spec.com_spec_tag != expected:
        return None, None, f"the port's side and the element's policy call for {expected}"
    return element, fields, None


class _GatedInit(NamedTuple):
    """One gated com-spec's own init value: its block, its outcome, and whether the element states an ``init``.

    The element's ``init`` is what the output holds there when the port's own value is not carried.
    """

    block: str
    outcome: PortInitOutcome
    element_has_init: bool


def port_init_not_carried(element: str) -> str:
    """The opening of every line naming a port's own init value not carried, followed by the reason."""
    return f"INIT-VALUE of a com-spec not carried: data element '{element}': "


def port_init_radix(port_by_path: Mapping[str, PortOutcome]) -> list[PortInitRadix]:
    """Every radix line of an own init value a kept port carries from a hexadecimal spelling."""
    return [
        PortInitRadix(outcome.port.name, element, line)
        for outcome in port_by_path.values()
        if outcome.port is not None
        for element, line in outcome.init_radix
    ]


def port_init_equivalents(port_by_path: Mapping[str, PortOutcome]) -> list[PortInitEquivalent]:
    """Every own init value a kept port carries by equivalence, at its report key."""
    return [
        PortInitEquivalent(outcome.port.name, element, key)
        for outcome in port_by_path.values()
        if outcome.port is not None
        for element, key in outcome.init_equivalents
    ]


def port_init_labels(port_by_path: Mapping[str, PortOutcome]) -> list[PortInitLabels]:
    """Every held ``SHORT-LABEL`` line of a kept port's own init values."""
    return [
        PortInitLabels(outcome.port.name, element, key, lost)
        for outcome in port_by_path.values()
        if outcome.port is not None
        for element, key, lost in outcome.init_labels
    ]


def held_stub_com_specs(port_by_path: Mapping[str, PortOutcome]) -> list[HeldStubComSpecs]:
    """Every kept port's com-specs held for the stub decision."""
    return [
        HeldStubComSpecs(outcome.port.name, outcome.raw, outcome.port.direction, outcome.held_com_specs)
        for outcome in port_by_path.values()
        if outcome.port is not None and outcome.held_com_specs
    ]


def late_ports(port_by_path: Mapping[str, PortOutcome]) -> list[LatePort]:
    """Every kept port a late-resolving policy decides after the target is read, in port order."""
    return [
        LatePort(outcome.port.name, outcome.raw, outcome.port.direction)
        for outcome in port_by_path.values()
        if outcome.port is not None and outcome.late
    ]


def com_spec_member_misses(port_by_path: Mapping[str, PortOutcome]) -> list[ComSpecMemberMiss]:
    """Every com-spec a kept port names a member its interface lacks by, in port order."""
    return [miss for outcome in port_by_path.values() if outcome.port is not None for miss in outcome.member_misses]


def report_port_init_labels(
    labels: Sequence[PortInitLabels],
    skip_log: SkipLog,
    *,
    holds_no_init_value: Callable[[str, str], bool] | None = None,
) -> None:
    """Record each held ``SHORT-LABEL`` line (:func:`port_init_lines`) whose com-spec still holds an ``INIT-VALUE``.

    The label difference the line accounts for exists only while the output
    holds an ``INIT-VALUE`` there; an unspent line would cover another
    com-spec's at the same key. *holds_no_init_value* ``(port, data element)``
    answers whether a pass after the mapping took it away (``import model``'s
    stub passes); ``import component`` mints no type stub and passes none.
    """
    for port, element, key, lost in labels:
        if holds_no_init_value is not None and holds_no_init_value(port, element):
            continue
        report_port_init_label_loss(key, element, lost, skip_log)


def gated_port_inits(
    p: SwcPortInfo,
    direction: str,
    interface: Interface | None,
    port_inits: Mapping[PortInitKey, PortInitOutcome],
) -> dict[str, _GatedInit]:
    """The port's own init values, by data element name, of the com-specs the writer writes back.

    One entry per com-spec that passes :func:`_gate_data_com_spec` and states
    a value of its own; a refused com-spec is reported whole by
    :func:`com_spec_losses`, which covers its ``INIT-VALUE``. The
    ``registry.PortInitKey`` includes the com-spec's and the port's positions,
    so the outcome found is the gated com-spec's own -- never a later second
    com-spec's, never a same-named sibling port's. Empty unless the interface
    is a mapped sender/receiver one.
    """
    if not isinstance(interface, SRInterface):
        return {}
    elements = {element.name: element for element in interface.data_elements}
    gated: dict[str, _GatedInit] = {}
    seen: set[str] = set()
    for spec in p.data_element_com_specs:
        element, _fields, why = _gate_data_com_spec(p, direction, elements, spec, seen)
        if why is not None:
            continue
        element = required(element, _GATE_PAIR)
        block = spec.block_tag or COM_SPEC_BLOCK[direction]
        outcome = port_inits.get(PortInitKey.of_com_spec(p, spec, block))
        if outcome is not None:
            gated[element.name] = _GatedInit(block, outcome, element.init is not None)
    return gated


def port_init_lines(
    p: SwcPortInfo,
    gated: Mapping[str, _GatedInit],
    skip_log: SkipLog,
    unresolved: UnresolvedReferences | None,
    *,
    carries_com_specs: bool,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[tuple[str, str, int]]]:
    """The lines a kept port's own init values take, and the radix line of each carried one.

    Per gated com-spec, in the element order the port's com-specs give:

    * a value not carried (unreadable, not of the element's type's shape, or on
      a composition's port, which has no ``com_specs``) is one line at
      ``({port}/{block}, INIT-VALUE)``; where the element's type is an
      unresolved path kept as is, the line is chained to it and names the
      external type stub it becomes;
    * the labels the writer does not write back are **one** line at
      ``({port}/{block}, SHORT-LABEL)``, **held** rather than recorded
      (:func:`report_port_init_labels`), and only when both sides of the
      comparison hold labels: the value is written in place, or the writer
      answers with a reference to the element's constant, which exists only when
      the element states an ``init``. Two constant references compare no labels;
    * a value the output states at the port (carried, or the element's own in
      its place) takes the lines of how it is written other than the source
      wrote it (``PortInitOutcome.value_lines``), each at
      ``({port}/{block}, INIT-VALUE)``;
    * a value equal to the element's own is carried by equivalence: no entry.

    Returns:
        ``(element, radix line)`` per carried value read from a hexadecimal
        spelling; ``(element, key)`` per value carried by equivalence, which the
        orchestrator names once a later pass drops the element's ``init``; and
        ``(element, key, labels lost)`` per held label line.
    """
    radix: list[tuple[str, str]] = []
    equivalents: list[tuple[str, str]] = []
    labels: list[tuple[str, str, int]] = []
    for element_name, (block, outcome, element_has_init) in gated.items():
        key = f"{p.path}/{block}"
        carried = carries_com_specs and outcome.value is not None
        if outcome.reason is not None or (outcome.value is not None and not carries_com_specs):
            why = (
                outcome.reason
                if outcome.reason is not None
                else not_supported(
                    "a composition's port carries no com-spec values, and SWCraft writes the element's own"
                )
            )
            if outcome.type_target is not None and outcome.once_stubbed is not None and unresolved is not None:
                reword = outcome.once_stubbed
                unresolved.chain_skip(
                    skip_log,
                    key,
                    "INIT-VALUE",
                    port_init_not_carried(element_name) + why.text,
                    target=outcome.type_target,
                    layer=LAYER_IMPLEMENTATION_TYPES,
                    # mypy types no lambda with defaulted parameters in a context (a checker limitation)
                    once_stubbed=lambda stub, element_name=element_name, reword=reword: (  # type: ignore[misc]
                        port_init_not_carried(element_name) + reword(stub)
                    ),
                    effect=REPORT,
                )
            else:
                skip_log.record_reason(
                    key, "INIT-VALUE", why, prefix=port_init_not_carried(element_name), effect=REPORT
                )
        elif carried or (outcome.value is None and element_has_init):
            for line in outcome.value_lines:
                _report_port_value_line(key, line, skip_log)
        if outcome.lost_labels and (carried or (outcome.in_place and element_has_init)):
            labels.append((element_name, key, outcome.lost_labels))
        if carried and outcome.radix_spellings:
            radix.append((element_name, init_radix_line(key, outcome.radix_spellings)))
        if outcome.value is None and outcome.reason is None:
            equivalents.append((element_name, key))
    return radix, equivalents, labels


def _report_port_value_line(key: str, line: CarriedValueLine, skip_log: SkipLog) -> None:
    """One line about how a port's value the output states is written other than the source wrote it.

    Keyed ``({port}/{block}, INIT-VALUE)``: the numerical form under a collapsed
    twin, a unit that is not the type's, a number read through its type's table.
    Recorded with the line's own category and rule.
    """
    skip_log.record(key, "INIT-VALUE", line.text, category=line.category, rule=line.rule, effect=REPORT)


def report_port_init_label_loss(key: str, element_name: str, lost: int, skip_log: SkipLog) -> None:
    """One descriptive line for the ``SHORT-LABEL``s a port's own init value loses.

    Keyed ``({port}/{block}, SHORT-LABEL)``: one line per com-spec, never one per
    label, because the comparison reports one difference per value. The count
    follows ``type_mapping.value_label_losses``.
    """
    skip_log.record(
        key,
        "SHORT-LABEL",
        f"{lost} SHORT-LABEL(s) of the port's own init value for data element '{element_name}' not carried: "
        "SWCraft labels an init value's record members with their field names and nothing else",
        category=SkipCategory.NOT_SUPPORTED,
        effect=REPORT,
    )


def port_com_specs(
    p: SwcPortInfo,
    direction: str,
    interface: Interface | None,
    port_inits: Mapping[str, _GatedInit],
) -> tuple[list[PortComSpec], frozenset[str]]:
    """A component port's ``com_specs``: what its com-specs state other than silently.

    Returned with the names of the data elements an entry states a
    ``queue_length`` for. A value equal to the writer's silent value is carried
    by equivalence, so a SWCraft-written file yields no entry. An entry is
    carried only where the model can hold it:

    * the port's interface is a mapped sender/receiver interface (a port on an
      external interface stub takes its entries in :func:`finish_stub_members`);
    * the com-spec passes :func:`_gate_data_com_spec`;
    * only the attributes its kind has a place for;
    * the port's own init value from *port_inits*, when it differs from the
      element's own -- also on an entry that states nothing else.

    What is not carried here is reported by :func:`com_spec_losses`.
    """
    if not isinstance(interface, SRInterface):
        return [], frozenset()
    elements = {element.name: element for element in interface.data_elements}
    entries: list[PortComSpec] = []
    with_queue_length: set[str] = set()
    seen: set[str] = set()
    for spec in p.data_element_com_specs:
        element, fields, why = _gate_data_com_spec(p, direction, elements, spec, seen)
        if why is not None:
            continue
        element_name, fields = required(element, _GATE_PAIR).name, required(fields, _GATE_PAIR)
        carried, _uncarried = com_spec_values(spec)
        stated: Mapping[str, Any] = {name: value for name, value in carried.items() if name in fields}
        if stated.get("queue_length") is not None:
            with_queue_length.add(element_name)
        own = port_inits.get(element_name)
        init = own.outcome.value if own is not None else None
        if stated or init is not None:
            entries.append(com_spec_entry(element_name, stated, init))
    return entries, frozenset(with_queue_length)


def com_spec_entry(element_name: str, stated: Mapping[str, Any], init: Any) -> PortComSpec:
    """One ``com_specs`` entry for *element_name*: the attributes *stated* and the port's own *init*.

    A stub port's entry never takes an ``init`` or a ``queue_length``
    (``rule:swc.port.com-spec-on-stub`` refuses both).
    """
    # Each attribute spelled as a keyword, never `**stated`: the coverage
    # oracle binds a construction site by its keywords.
    return PortComSpec(
        data_element=element_name,
        enable_update=stated.get("enable_update"),
        alive_timeout=stated.get("alive_timeout"),
        handle_never_received=stated.get("handle_never_received"),
        handle_timeout_type=stated.get("handle_timeout_type"),
        handle_out_of_range=stated.get("handle_out_of_range"),
        uses_end_to_end_protection=stated.get("uses_end_to_end_protection"),
        queue_length=stated.get("queue_length"),
        init=init,
    )


_WHOLE_COM_SPEC_REASON = (
    "{tag} not carried: {why} -- SWCraft writes one com-spec per data element or operation of the port's interface"
)


class ComSpecMemberMiss(NamedTuple):
    """A com-spec naming, under the port's interface path, a member that interface does not declare.

    On ``import component`` that is a reference the resulting project lacks: a
    dependency verdict, never a com-spec loss line. ``tag`` is the com-spec's
    kind, ``member_name`` the reference's last segment, ``is_operation`` whether
    it names an operation (else a data element) and ``interface_name`` the
    interface that answered the port.
    """

    port_name: str
    tag: str
    member_name: str
    is_operation: bool
    interface_name: str


def _member_miss(
    p: SwcPortInfo, interface: Interface, shape: ComSpecInfo, ref: str | None, *, is_operation: bool
) -> ComSpecMemberMiss | None:
    """The :class:`ComSpecMemberMiss` of a whole com-spec naming no member of the port's interface, or ``None``.

    ``None`` when the reference's parent is not the port's own interface path
    (a member is never bound by its leaf under another interface: the loss
    line stands) or the reference is no path at all.
    """
    parent, slash, member = (ref or "").rpartition("/")
    if not slash or parent != p.interface_ref or not member:
        return None
    return ComSpecMemberMiss(p.name, shape.tag, member, is_operation, interface.name)


def com_spec_losses(
    p: SwcPortInfo,
    direction: str,
    interface: Interface | None,
    *,
    carries_com_specs: bool,
    misses: list[ComSpecMemberMiss] | None = None,
) -> list[tuple[str, str, str]]:
    """What a kept port's com-specs state that neither the model nor the writer carries.

    ``(block, tag, reason)`` per loss, keyed ``({port}/{block}, tag)`` by the
    caller. A whole com-spec the writer does not write back -- of a kind the
    port's side, interface kind and element policy do not call for, in the other
    block, a second for one member, naming no member of the port's interface, or
    a queued element's on a **composition's** require port -- is one loss tagged
    with its kind. In a com-spec the writer does write, every unread child and
    every value :func:`~swcraft_tools.arxml_import.merge.com_spec_values` cannot
    carry is one loss by its tag: a text no model value spells, a value with no
    place on the kind, and on a composition's port (*carries_com_specs* false)
    every value other than the writer's silent one. On a non-queued receiver a
    filter other than a bare ``ALWAYS`` is a ``FILTER`` loss; on any other kind
    every ``FILTER`` is an unread child.

    A port on an external interface stub is not asked here; it is held for the
    stub decision (:func:`stub_com_spec_losses`).

    *misses* is ``import component``'s: a whole com-spec naming, under the
    port's interface path, a member that interface does not declare is appended
    to it as a :class:`ComSpecMemberMiss` instead of returned as a loss.
    """
    losses: list[tuple[str, str, str]] = []
    block = COM_SPEC_BLOCK[direction]
    seen: set[str] = set()
    elements = (
        {element.name: element for element in interface.data_elements} if isinstance(interface, SRInterface) else {}
    )
    operations = {op.name for op in interface.operations} if isinstance(interface, CSInterface) else set()
    side = _PortSide(
        port=p,
        direction=direction,
        interface=interface,
        carries_com_specs=carries_com_specs,
        misses=misses,
        block=block,
        elements_by_name=elements,
        operation_names=operations,
        members_seen=seen,
    )
    for shape in p.com_spec_shapes:
        _shape_com_spec_losses(shape, side, losses)
    return losses


@dataclass(frozen=True, kw_only=True)
class _PortSide:
    """What every com-spec of one kept port is judged against: the port, its interface and the members seen."""

    port: SwcPortInfo
    direction: str
    interface: Interface | None
    carries_com_specs: bool
    misses: list[ComSpecMemberMiss] | None
    block: str
    elements_by_name: Mapping[str, Any]
    operation_names: set[str]
    #: The data elements and operations a com-spec was already kept for; ``_gate_data_com_spec`` adds to it too.
    members_seen: set[str]


def _whole_loss(losses: list[tuple[str, str, str]], shape: ComSpecInfo, why: str) -> None:
    """Append the loss of the whole com-spec *shape*, for the reason *why*."""
    losses.append((shape.block_tag, shape.tag, _WHOLE_COM_SPEC_REASON.format(tag=shape.tag, why=why)))


def _shape_com_spec_losses(shape: ComSpecInfo, side: _PortSide, losses: list[tuple[str, str, str]]) -> None:
    """Append what one com-spec of the port states that neither the model nor the writer carries."""
    spec = shape.data
    interface, direction = side.interface, side.direction
    if interface is None:
        # A port kept with an unresolved reference (a conflicting group's
        # interface, or one the package selection left out).
        _whole_loss(losses, shape, "the port's interface is not imported, so there is no member to write it for")
        return
    if shape.block_tag != side.block:
        # Asked here of every kind of com-spec, a server's and a client's
        # included; the gate below asks it again of a data com-spec because
        # `port_com_specs` reaches the gate without this loop.
        _whole_loss(losses, shape, f"it sits in {shape.block_tag} of a {direction} port")
        return
    if isinstance(interface, SRInterface) and spec is not None:
        if _data_com_spec_losses(shape, spec, interface, side, losses):
            return
    elif isinstance(interface, CSInterface) and shape.tag in ("SERVER-COM-SPEC", "CLIENT-COM-SPEC"):
        if _operation_com_spec_losses(shape, interface, side, losses):
            return
    else:
        _whole_loss(losses, shape, f"a {shape.tag} has no place on a port of this interface kind")
        return
    losses.extend(_unread_com_spec_losses(shape, side.block))


def _data_com_spec_losses(
    shape: ComSpecInfo,
    spec: DataElementComSpecInfo,
    interface: SRInterface,
    side: _PortSide,
    losses: list[tuple[str, str, str]],
) -> bool:
    """Append the losses of one sender-receiver com-spec; ``True`` when the whole com-spec is lost."""
    p, direction, misses = side.port, side.direction, side.misses
    element, fields, why = _gate_data_com_spec(p, direction, side.elements_by_name, spec, side.members_seen)
    if why is not None:
        if (
            why == _NO_DATA_ELEMENT
            and misses is not None
            and (miss := _member_miss(p, interface, shape, spec.data_element_ref, is_operation=False)) is not None
        ):
            misses.append(miss)
        else:
            _whole_loss(losses, shape, why)
        return True
    element, fields = required(element, _GATE_PAIR), required(fields, _GATE_PAIR)
    queued = element.sw_impl_policy == "queued"
    if queued and direction == "require" and not side.carries_com_specs:
        _whole_loss(
            losses,
            shape,
            "a composition's port carries no queue length, "
            "and SWCraft writes no com-spec for a queued element on a composition's require port",
        )
        return True
    losses.extend(
        _data_com_spec_value_losses(shape, spec, side.block, fields, carries_com_specs=side.carries_com_specs)
    )
    return False


def _operation_com_spec_losses(
    shape: ComSpecInfo, interface: CSInterface, side: _PortSide, losses: list[tuple[str, str, str]]
) -> bool:
    """Append the losses of one server or client com-spec; ``True`` when the whole com-spec is lost."""
    p, direction, misses, seen = side.port, side.direction, side.misses, side.members_seen
    server = shape.server
    if shape.tag != ("SERVER-COM-SPEC" if direction == "provide" else "CLIENT-COM-SPEC"):
        _whole_loss(losses, shape, f"a {direction} port on a client-server interface takes the other kind")
        return True
    # The writer writes one com-spec per operation of the interface, so
    # one naming another operation, or a second for one, is lost.
    named = server if server is not None else shape.client
    if named is not None:
        parent, slash, operation = (named.operation_ref or "").rpartition("/")
        if not slash or parent != p.interface_ref or operation not in side.operation_names:
            if (
                misses is not None
                and (miss := _member_miss(p, interface, shape, named.operation_ref, is_operation=True)) is not None
            ):
                misses.append(miss)
            else:
                _whole_loss(losses, shape, "it names no operation of the port's interface")
            return True
        if operation in seen:
            _whole_loss(losses, shape, "it is a second com-spec for one operation")
            return True
        seen.add(operation)
    if not side.carries_com_specs:
        losses.extend(_composition_queue_length_losses(shape, side.block))
    return False


def unreadable_time_value_reason(tag: str, text: str, holder: str) -> str:
    """The line of a ``TIME-VALUE`` text no finite number reads, whose *holder* is not imported.

    Such a text is never read as 0. ``TIME-VALUE--SIMPLE`` restricts ``xsd:double`` with no
    facet of its own (XSD R4.3.0:88606-88608; R4.2.2:76972-76974), and
    ``arxml_reader.parse_float_literal`` reads that lexical space and refuses its
    non-finite three. ``MINIMUM-START-INTERVAL`` and a timing event's ``PERIOD`` are
    numbers the model always holds, so the runnable or the event is not carried. The
    text is quoted by ``repr``, so a no-break space or a full-width digit shows as itself.
    """
    return (
        f"{tag} {text!r} not carried: the text could not be read as a number (a TIME-VALUE is a finite "
        f"xsd:double), and SWCraft never reads it as 0 -- the {holder} is not imported"
    )


def _data_com_spec_value_losses(
    shape: ComSpecInfo,
    spec: DataElementComSpecInfo,
    block: str,
    fields: frozenset[str],
    *,
    carries_com_specs: bool,
) -> list[tuple[str, str, str]]:
    """The loss lines for the values of a sender or receiver com-spec the writer writes back.

    A value no model value spells, a carried value the com-spec's kind (*fields*)
    has no place for -- every non-silent value on a composition's port, which
    carries no ``com_specs`` (*carries_com_specs* false) -- a silent value the
    kind has no place for, and a ``FILTER`` other than a bare ``ALWAYS``.
    """
    losses: list[tuple[str, str, str]] = []
    carried, uncarried = com_spec_values(spec)
    for tag, text in uncarried.items():
        losses.append((block, tag, f"{tag} value '{text}' of a com-spec not carried: no model value spells it"))
    for name, _value in carried.items():
        if carries_com_specs and name in fields:
            continue
        tag = next((t for t, a in COM_SPEC_SILENT_VALUES.items() if a.field == name), "QUEUE-LENGTH")
        losses.append(
            (
                block,
                tag,
                f"{tag} of a com-spec not carried: "
                + (
                    f"a {shape.tag} has no place for it"
                    if carries_com_specs
                    else "a composition's port carries no com-spec values, and SWCraft writes the silent one"
                ),
            )
        )
    for tag in silent_values_without_place(spec):
        losses.append((block, tag, f"{tag} of a com-spec not carried: a {shape.tag} has no place for it"))
    if spec.com_spec_tag == FILTER_COM_SPEC_KIND and not spec.filter_is_silent:
        # Elsewhere a FILTER, silent or not, is one unread child.
        losses.append((block, "FILTER", "FILTER other than DATA-FILTER-TYPE ALWAYS alone not carried"))
    return losses


def _composition_queue_length_losses(shape: ComSpecInfo, block: str) -> list[tuple[str, str, str]]:
    """The loss line for a composition port's ``SERVER-COM-SPEC`` whose queue length is not 1.

    The writer emits ``QUEUE-LENGTH`` 1 and a composition's port carries no
    ``com_specs``, so another length is not carried. Read as :func:`server_queue_length_losses` reads a component's
    (``0x1`` is 1, an absent length states nothing to lose), but recorded as a
    loss line, since a composition keeps no list of its own.
    """
    server = shape.server
    if server is None or server.queue_length is None:
        return []
    if parse_int_literal(server.queue_length, grammar="positive-integer") == SERVER_QUEUE_LENGTH:
        return []
    return [
        (
            block,
            "QUEUE-LENGTH",
            f"QUEUE-LENGTH {server.queue_length} of a SERVER-COM-SPEC not carried: a composition's port carries no "
            f"com-spec values, and SWCraft writes QUEUE-LENGTH {SERVER_QUEUE_LENGTH}",
        )
    ]


def _unread_com_spec_losses(shape: ComSpecInfo, block: str) -> list[tuple[str, str, str]]:
    """One loss line per child and attribute of a written-back com-spec SWCraft does not read."""
    return [
        (block, tag, f"{tag} of a {shape.tag} is not read by SWCraft -- not imported or preserved")
        for tag in [*unread_com_spec_children(shape, read_com_spec_children(shape.tag)), *shape.attributes]
    ]


def stub_com_spec_losses(
    shape: ComSpecInfo, direction: str, *, carries_com_specs: bool
) -> tuple[list[tuple[str, str, str]], dict[str, Any]]:
    """What a com-spec naming a listed stub member states that the stub port's derivation does not write.

    The writer derives a ``SERVER-COM-SPEC`` with ``QUEUE-LENGTH`` 1 or a
    non-queued sender or receiver com-spec with the silent values a
    ``com_specs`` entry replaces. Returns the loss lines and the values a
    component port's entry carries. The ``INIT-VALUE`` is not carried: there is
    no type to carry it against, and its line is ``type_mapping``'s.
    """
    block = COM_SPEC_BLOCK[direction]
    losses: list[tuple[str, str, str]] = []
    stated: dict[str, Any] = {}
    spec = shape.data
    if spec is not None:
        fields = COM_SPEC_KIND_FIELDS[shape.tag]
        losses.extend(_data_com_spec_value_losses(shape, spec, block, fields, carries_com_specs=carries_com_specs))
        if carries_com_specs:
            carried, _uncarried = com_spec_values(spec)
            stated = {name: value for name, value in carried.items() if name in fields}
    elif not carries_com_specs:
        losses.extend(_composition_queue_length_losses(shape, block))
    losses.extend(_unread_com_spec_losses(shape, block))
    return losses, stated


def queued_element(interface: Interface, name: str) -> bool:
    """Whether *interface* is a sender/receiver interface whose first data element *name* is queued."""
    if not isinstance(interface, SRInterface):
        return False
    element = next((element for element in interface.data_elements if element.name == name), None)
    return element is not None and element.sw_impl_policy == "queued"


def queued_elements_without_queue_length(
    p: SwcPortInfo, direction: str, interface: Interface | None, with_queue_length: frozenset[str]
) -> list[SkipReason]:
    """One reason per queued data element a kept component require port states no queue length for.

    The port is carried as stated, with no invented ``queue_length``, so the
    model is one ``check-model`` and ``generate arxml`` refuse
    (``rule:swc.port.queued-receiver-without-queue-length``). The category
    follows what the file states:

    * no ``QUEUED-RECEIVER-COM-SPEC`` of the port names the element: the file
      breaks ``[TPS_SWCT_01219]`` (a queued element's com-spec *shall be defined*);
    * one does, with no ``QUEUE-LENGTH`` the model carries: no quoted rule is
      broken, and the line is SWCraft's (``queueLength`` has multiplicity 1 in
      the class table and no default).

    *with_queue_length* holds the elements the port's carried entries state a
    ``queue_length`` for. What this does not reach: a composition's port (it
    carries no queue length at all) and a port on an external interface stub.
    """
    if direction != "require" or not isinstance(interface, SRInterface):
        return []
    defined = {
        (spec.data_element_ref or "").rpartition("/")[2]
        for spec in p.data_element_com_specs
        if spec.com_spec_tag == "QUEUED-RECEIVER-COM-SPEC"
        and (not spec.block_tag or spec.block_tag == COM_SPEC_BLOCK["require"])
        and (spec.data_element_ref or "").rpartition("/")[0] == p.interface_ref
    }
    reasons: list[SkipReason] = []
    seen: set[str] = set()
    for element in interface.data_elements:
        if element.name in seen:
            continue
        seen.add(element.name)
        if element.sw_impl_policy != "queued" or element.name in with_queue_length:
            continue
        tail = (
            "the port is imported with no queue_length for it, and the model is one check-model refuses "
            "(rule:swc.port.queued-receiver-without-queue-length)"
        )
        if element.name in defined:
            reasons.append(
                not_supported(
                    f"the QUEUED-RECEIVER-COM-SPEC of queued data element '{element.name}' states no QUEUE-LENGTH "
                    f"SWCraft carries, and neither AUTOSAR nor SWCraft defaults one; {tail}"
                )
            )
        else:
            reasons.append(
                SkipReason(
                    f"no QUEUED-RECEIVER-COM-SPEC is defined for queued data element '{element.name}'; {tail}",
                    SkipCategory.EXPORT_DEFECT,
                    StandardRule.QUEUED_COM_SPEC_DEFINED,
                )
            )
    return reasons


def report_refused_combination(path: str, tag: str, reason: SkipReason, skip_log: SkipLog) -> None:
    """One line for a combination the import carries as stated and ``check-model`` refuses. Behavioural.

    Nothing is dropped, so the line is the only place the import says the model
    will not pass the gate: a queued element with no queue length, a
    composition's port on a service interface (``[constr_1174]``) and a by-value
    read of a queued element (``[constr_1277]``).
    """
    skip_log.record_reason(path, tag, reason, effect=ABORT)


def report_com_spec_loss(port_path: str, block: str, tag: str, reason: str, skip_log: SkipLog) -> None:
    """One com-spec child, attribute, value or whole com-spec not carried.

    Descriptive: a com-spec value SWCraft does not carry is one line under *Not
    carried from the file*, never a refusal.
    """
    skip_log.record(f"{port_path}/{block}", tag, reason, category=SkipCategory.NOT_SUPPORTED, effect=REPORT)


#: The three reasons a stub port's com-spec is not carried, each true of its case alone: a shape or block
#: the derivation never writes; a second com-spec for one member; a member the stub does not list.
F5_NOT_DERIVED = (
    "SWCraft writes a stub port's com-specs from the members the stub lists -- a server or a client com-spec, "
    "or a non-queued sender or receiver com-spec in the port's own block -- and this com-spec is none of them"
)
F5_REPEATED = "another com-spec of the port names the same member, and SWCraft writes one com-spec per listed member"
F5_UNLISTED = "it names no member the stub lists, and SWCraft writes a com-spec for a listed member only"


def report_stub_com_spec(port_path: str, block: str, tag: str, why: str, skip_log: SkipLog) -> None:
    """A com-spec of a port imported on an external interface stub, not carried. Descriptive.

    The writer derives a stub port's com-specs from the members the stub lists;
    every other com-spec is one line here, with the clause *why* true of it.
    """
    skip_log.record(
        f"{port_path}/{block}",
        tag,
        f"{tag} of a port on an external interface stub not carried: {why}",
        category=SkipCategory.NOT_SUPPORTED,
        effect=REPORT,
    )


def stub_member_of(shape: ComSpecInfo, direction: str) -> tuple[str, str] | None:
    """``(member kind, member reference)`` of a com-spec a stub port's derivation writes back, or ``None``.

    The derivation writes, per listed member, a ``SERVER-COM-SPEC`` or a
    ``CLIENT-COM-SPEC`` on a client-server stub's port and a non-queued sender
    or receiver com-spec on a sender-receiver one, in the port's own block. Any
    other com-spec -- queued, of the other side, mode-switch, in the other
    block, naming no member -- returns ``None``.
    """
    if shape.block_tag and shape.block_tag != COM_SPEC_BLOCK[direction]:
        return None
    if shape.tag == "SERVER-COM-SPEC" and direction == "provide":
        ref = shape.server.operation_ref if shape.server is not None else None
        return ("operations", ref) if ref else None
    if shape.tag == "CLIENT-COM-SPEC" and direction == "require":
        ref = shape.client.operation_ref if shape.client is not None else None
        return ("operations", ref) if ref else None
    if shape.tag == _COM_SPEC_KINDS[(direction, False)][0]:
        ref = shape.data.data_element_ref if shape.data is not None else None
        return ("data_elements", ref) if ref else None
    return None


def hold_stub_com_specs(
    p: SwcPortInfo, direction: str, unresolved: UnresolvedReferences, skip_log: SkipLog
) -> tuple[HeldComSpec, ...]:
    """The com-specs of a kept port on a target that may become an interface stub, held for its decision.

    The first com-spec naming each member is held for :func:`finish_stub_members`
    and stages that member: server, client and sender/receiver com-specs all
    list a member (a ``ClientComSpec`` references its ``ClientServerOperation``
    in the role ``ServerComSpec.operation`` has, SWCT R4.2.2 Tables 4.73 / 4.74,
    R4.3.0 Tables 4.75 / 4.76). Every other com-spec gets its line at once.
    """
    held: list[HeldComSpec] = []
    seen: set[tuple[str, str]] = set()
    for shape in p.com_spec_shapes:
        member = stub_member_of(shape, direction)
        if member is None or member in seen:
            why = F5_NOT_DERIVED if member is None else F5_REPEATED
            report_stub_com_spec(p.path, shape.block_tag, shape.tag, why, skip_log)
            continue
        seen.add(member)
        kind, ref = member
        unresolved.stage_member(p.interface_ref or "", kind=kind, member_ref=ref, port_path=p.path)
        held.append(HeldComSpec(shape, kind, ref))
    return tuple(held)


def report_disabled_mode(event_path: str, reason: str, skip_log: SkipLog) -> None:
    """A disabled mode not carried, and not because its context port was skipped. Behavioural.

    One entry per ``DISABLED-MODE-IREF``: on an event kind other than a timing or
    a data-received event, through a context port that is no port of the
    component, or with a mode reference absent or not an absolute path.
    """
    skip_log.record(event_path, "DISABLED-MODE-IREFS", reason, category=SkipCategory.NOT_SUPPORTED, effect=ABORT)


def _disabled_mode(mode: DisabledModeInfo, port: Port) -> DisabledMode | None:
    """One disabled mode through a kept *port*, or ``None`` when a reference is absent or not an absolute path."""
    if mode.mode_group_ref is None or mode.mode_ref is None:
        return None
    try:
        return DisabledMode(port=port.name, mode_group_ref=mode.mode_group_ref, mode_ref=mode.mode_ref)
    except ValidationError:
        return None


def disabled_modes(event: SwcEventInfo, port_by_path: dict[str, PortOutcome], skip_log: SkipLog) -> list[DisabledMode]:
    """A timing or a data-received event's ``disabled_modes``, in source order.

    Each ``DISABLED-MODE-IREF`` binds its ``CONTEXT-PORT-REF`` by exact path to
    one of the component's own ports and carries the two mode references
    verbatim. A reference whose context port was **skipped** is one chained line
    at the event, and the event is kept without it. Whether a carried port is a
    ``require`` port on a mode-switch interface stub is ``check-model``'s
    ``rule:swc.timing_event.disabled-mode-port``.
    """
    modes: list[DisabledMode] = []
    for mode in event.disabled_modes:
        outcome = port_by_path.get(mode.context_port_ref or "")
        if outcome is None:
            report_disabled_mode(
                event.path,
                "disabled mode not carried: its CONTEXT-PORT-REF names no port of this component",
                skip_log,
            )
            continue
        if outcome.port is None:
            skip_log.record_chained(
                event.path,
                "DISABLED-MODE-IREFS",
                f"disabled mode not carried: its context port {mode.context_port_ref} was skipped "
                f"({outcome.skip_entry.reason})",
                root=outcome.skip_entry,
            )
            continue
        carried = _disabled_mode(mode, outcome.port)
        if carried is not None:
            modes.append(carried)
        else:
            report_disabled_mode(
                event.path,
                "disabled mode not carried: a mode reference is absent or not an absolute path",
                skip_log,
            )
    return modes


def _skip_port(
    skip_log: SkipLog,
    port_by_path: dict[str, PortOutcome],
    p: SwcPortInfo,
    reason: SkipReason,
    *,
    effect: SkipEffect,
) -> None:
    """Skip+report one raw port and index its entry under its path (first outcome wins).

    *effect* has no default: every caller states what the line does to ``import component``.
    """
    entry = skip_log.record_reason(p.path, p.kind, reason, effect=effect)
    port_by_path.setdefault(p.path, PortOutcome(raw=p, port=None, skip=entry))


#: The children of a port API option with both features off and nothing else: exactly one of each
#: (``group PORT-API-OPTION``, XSD 4.2.2 ``:50283-50339``, 4.3.0 ``:57101-57168``).
_PORT_API_OPTION_CHILDREN = frozenset({"PORT-REF", "ENABLE-TAKE-ADDRESS", "INDIRECT-API"})
#: ``AR:BOOLEAN``'s false spellings, matched on the raw text: its simple type is the pattern
#: ``0|1|true|false`` on ``xsd:string`` (``BOOLEAN--SIMPLE``, XSD 4.2.2 ``:69226-69230``, 4.3.0
#: ``:79700-79704``), so a padded ``false`` matches no alternative and is not false.
_FALSE_SPELLINGS = frozenset({"false", "0"})
_NO_PORT_API_OPTION = "SWCraft carries no port API option"
#: The one descriptive option line: an option with both features off requests nothing -- each feature
#: acts only when ``true`` (``PortAPIOption``'s table, SWCT R4.3.0 ``:29670-29674``, ``:29684-29690`` /
#: R4.2.2 ``:26732-26736``, ``:26746-26752``; ``[TPS_SWCT_01355]`` R4.3.0 ``:29737-29741`` / R4.2.2
#: ``:26789-26792``; ``[TPS_SWCT_01356]`` R4.3.0 ``:29749-29752`` / R4.2.2 ``:26800-26803``) -- so
#: refusing a component for it would be disproportionate; every other option's line stops ``import component``.
_PORT_API_OPTION_OFF = (
    "PORT-API-OPTION states both of its features off: it requests nothing, and SWCraft carries no port API option"
)


def _port_api_option_anchor(option: PortApiOptionInfo) -> str | None:
    """The key path of *option*'s line: its ``PORT-REF`` text as written, ``None`` when there is none to key by."""
    if option.port_ref is None or not option.port_ref.strip():
        return None
    return option.port_ref


def _port_api_option_reason(
    option: PortApiOptionInfo, *, root: SkipEntry | None, second: bool
) -> tuple[str | None, SkipEntry | None]:
    """Why *option* is not carried, with the port entry it is chained to.

    The first reason that holds is named; ``None`` for an option with both
    features off on a kept port, whose descriptive line the caller writes
    (:data:`_PORT_API_OPTION_OFF`) -- the effect is decided by that ``None``,
    never by comparing a reason's text. *root* is the named port's own skip
    entry at ``(PORT-REF text, DEST)``; *second* whether an earlier option of
    the behaviour states the same ``PORT-REF`` text and ``DEST``.
    """
    if option.stated_attributes:
        stated = ", ".join(f"{attribute} on {tag}" for tag, attribute in option.stated_attributes)
        return (
            f"PORT-API-OPTION states the attribute {stated}, beyond its PORT-REF's DEST -- {_NO_PORT_API_OPTION}",
            None,
        )
    anchor = _port_api_option_anchor(option)
    if anchor is None:
        return f"PORT-API-OPTION has no PORT-REF, or an empty one -- {_NO_PORT_API_OPTION}", None
    if not option.referenced_kinds:
        return f"PORT-API-OPTION's PORT-REF names no port of this component -- {_NO_PORT_API_OPTION}", None
    if option.port_ref_dest not in option.referenced_kinds:
        return (
            f"PORT-API-OPTION's PORT-REF DEST {option.port_ref_dest!r} is not the kind of the port it names -- "
            f"{_NO_PORT_API_OPTION}",
            None,
        )
    if root is not None:
        return (
            f"PORT-API-OPTION of port {anchor}, which is not imported ({root.reason}) -- {_NO_PORT_API_OPTION}",
            root,
        )
    if option.port_ref_dest not in MAPPED_PORT_KINDS:
        # A PR port or an unrecognized kind has its own entry (the mapper's skip, the
        # reader's); kept so a port without one is never taken for a kept one.
        return f"PORT-API-OPTION names a {option.port_ref_dest}, which is not imported -- {_NO_PORT_API_OPTION}", None
    if second:
        return f"a second PORT-API-OPTION for one port -- {_NO_PORT_API_OPTION}", None
    extra = sorted({tag for tag in option.child_tags if tag not in _PORT_API_OPTION_CHILDREN})
    if extra:
        return f"PORT-API-OPTION carries {', '.join(extra)}, which SWCraft does not read -- {_NO_PORT_API_OPTION}", None
    if option.child_tags.count("PORT-REF") != 1:
        return f"PORT-API-OPTION states PORT-REF more than once -- {_NO_PORT_API_OPTION}", None
    flags = (option.enable_take_address, option.indirect_api)
    if any(len(texts) != 1 or texts[0] not in _FALSE_SPELLINGS for texts in flags):
        return (
            "PORT-API-OPTION's ENABLE-TAKE-ADDRESS or INDIRECT-API is absent, stated twice or not false -- "
            f"{_NO_PORT_API_OPTION}",
            None,
        )
    return None, None


def report_port_api_options(raw: SwcInfo, skip_log: SkipLog, reader_log: SkipLog) -> None:
    """One line per source ``PORT-API-OPTION``, behavioural except the both-features-off one.

    SWCraft carries no port API option and the writer writes none. An option for which all five clauses below hold
    requests nothing and gets a **descriptive** line (:data:`_PORT_API_OPTION_OFF`); every other option's line is
    behavioural:

    1. its ``PORT-REF`` names a **kept** P- or R-port of this component, with that port's kind as ``DEST``: the port
       is among the component's ports at that path, and neither this mapper's log nor the reader's holds an entry at
       ``(port path, port kind)`` (an entry under another tag leaves the port kept);
    2. it is the first option of the behaviour stating that ``PORT-REF`` text and ``DEST``, in document order;
    3. its children are exactly one ``PORT-REF``, one ``ENABLE-TAKE-ADDRESS`` and one ``INDIRECT-API``;
    4. it states no attribute but the ``PORT-REF``'s ``DEST``;
    5. each flag's raw text is ``false`` or ``0`` (:data:`_FALSE_SPELLINGS`).

    A behavioural line is keyed ``(PORT-REF text as written, PORT-API-OPTION)``; an option with no or an empty
    ``PORT-REF`` keeps the behaviour's shared key ``({behaviour}/PORT-API-OPTIONS, PORT-API-OPTION)``. An option
    naming a port the import does not keep is chained to that port's own entry and inherits its category, rule and
    effect. A missing flag is never guessed. An option of a skipped component or of a behaviour after the first is
    covered by that component's or the reader's line.
    """
    options = raw.port_api_options
    if not options:
        return
    # Each named port's own entry, taken before this component's option lines are
    # recorded; an indexed lookup, never a scan of logs that grow with every component.
    roots: dict[tuple[str | None, str | None], SkipEntry] = {}
    for option in options:
        if option.port_ref is None or option.port_ref_dest is None:
            continue
        key = (option.port_ref, option.port_ref_dest)
        root = skip_log.first_tagged(*key) or reader_log.first_tagged(*key)
        if root is not None:
            roots.setdefault(key, root)
    seen: set[tuple[str | None, str | None]] = set()
    for option in options:
        option_key = (option.port_ref, option.port_ref_dest)
        second = option.port_ref is not None and option_key in seen
        if option.port_ref is not None:
            seen.add(option_key)
        reason, root = _port_api_option_reason(option, root=roots.get(option_key), second=second)
        path = _port_api_option_anchor(option) or option.container_path
        if reason is None:
            skip_log.record(
                path, "PORT-API-OPTION", _PORT_API_OPTION_OFF, category=SkipCategory.NOT_SUPPORTED, effect=REPORT
            )
        elif root is not None:
            skip_log.record_chained(path, "PORT-API-OPTION", reason, root=root)
        else:
            skip_log.record(path, "PORT-API-OPTION", reason, category=SkipCategory.NOT_SUPPORTED, effect=ABORT)


_PortDirection = Literal["provide", "require"]


@dataclass(frozen=True)
class PortScope:
    """What every raw port of one owner shares while :func:`map_ports` maps it; its caller builds it once per owner.

    Attributes:
        owner_name: The component's or the composition's name, for the duplicate-name line.
        interface_path_to_name: The mapped interfaces' names by full path.
        skip_log: The log the ports' lines go to.
        unresolved: The unresolved-reference policy, or ``None`` without one.
        field_id: The model field an unresolved interface reference is kept for
            (``swc.port.interface`` on a component, the composition port's own on a composition).
        variant_rich: Whether the file is variant-rich, which decides a duplicate name's line.
        declared: Every path the export declares.
        chain_logs: The logs searched, in order, for a skipped interface's own entry.
        interface_by_name: The mapped interfaces by name on a component, whose ports carry com-specs;
            ``None`` on a composition.
        report_interfaces: The interfaces a composition's com-specs are judged against; ``None`` on a component.
        port_inits: The ports' own initial values' outcomes, never defaulted.
    """

    owner_name: str
    interface_path_to_name: dict[str, str]
    skip_log: SkipLog
    unresolved: UnresolvedReferences | None
    field_id: str
    variant_rich: bool
    declared: Collection[str]
    chain_logs: Sequence[SkipLog]
    interface_by_name: Mapping[str, Interface] | None
    report_interfaces: Mapping[str, Interface] | None
    port_inits: Mapping[PortInitKey, PortInitOutcome]


class _PortJudgement(NamedTuple):
    """What the judgement of one kept port's com-specs and initial values leaves for its `PortOutcome`."""

    init_radix: list[tuple[str, str]]
    init_equivalents: list[tuple[str, str]]
    init_labels: list[tuple[str, str, int]]
    held_com_specs: tuple[HeldComSpec, ...]
    member_misses: tuple[ComSpecMemberMiss, ...]
    late: bool


def _port_interface(scope: PortScope, p: SwcPortInfo, port_by_path: dict[str, PortOutcome]) -> tuple[str, bool] | None:
    """The interface name a raw port is kept with and whether it is on a stub, or ``None`` with the port skipped.

    A port with no interface reference, or one whose interface was skipped or
    is declared nowhere without a policy to keep it, is skipped with its reason.
    With an unresolved policy a path declared nowhere is kept as the export's own
    path (the port is *on a stub* when no tier has answered it yet).
    """
    skip_log = scope.skip_log
    unresolved = scope.unresolved
    if not p.interface_ref:
        # SWCraft's limit, not the file's defect (`[TPS_GST_00057]`).
        _skip_port(skip_log, port_by_path, p, not_supported(_PORT_WITHOUT_INTERFACE_REASON), effect="abort")
        return None
    interface_name = scope.interface_path_to_name.get(p.interface_ref)
    on_stub = interface_name is None and unresolved is not None and unresolved.cause(p.interface_ref) == CAUSE_ABSENT
    if interface_name is None and unresolved is not None:
        # An unresolved reference is kept as the export's own path, never bound to
        # a same-named element. `field_id` is the only discriminator between the
        # component and the composition role: the referrer's `tag` is the port's kind.
        interface_name = unresolved.keep(
            p.interface_ref,
            UnresolvedReferrer(
                path=p.path,
                tag=p.kind,
                attribute=("PROVIDED-INTERFACE-TREF" if p.kind == "P-PORT-PROTOTYPE" else "REQUIRED-INTERFACE-TREF"),
                field=scope.field_id,
            ),
        )
    if interface_name is None:
        # With a policy, only a declared interface SWCraft skipped reaches here.
        if p.interface_ref in scope.declared:
            # The port inherits the interface's own entry.
            skip = chained_reason(
                f"unresolved reference {p.interface_ref} (interface was skipped)",
                cause_path=p.interface_ref,
                chain_logs=scope.chain_logs,
            )
        else:
            skip = SkipReason(
                f"unresolved reference {p.interface_ref} (the file declares no interface at that path)",
                SkipCategory.OUTSIDE_FILE,
            )
        _skip_port(skip_log, port_by_path, p, skip, effect="abort")
        return None
    return interface_name, on_stub


def _report_port_com_specs(
    scope: PortScope, p: SwcPortInfo, direction: _PortDirection, interface: Interface | None
) -> tuple[ComSpecMemberMiss, ...]:
    """Report a kept port's com-spec losses on a mapped interface; return the members its interface lacks.

    Under a late-resolving policy (``import component``) a com-spec naming a
    member its own interface lacks is a dependency verdict, decided by the late
    pass, and comes back as a miss instead of a line.
    """
    unresolved = scope.unresolved
    interface_by_name = scope.interface_by_name
    misses: list[ComSpecMemberMiss] | None = (
        [] if unresolved is not None and unresolved.resolves_late and interface_by_name is not None else None
    )
    for block, tag, reason in com_spec_losses(
        p,
        direction,
        interface,
        carries_com_specs=interface_by_name is not None,
        misses=misses,
    ):
        report_com_spec_loss(p.path, block, tag, reason, scope.skip_log)
    return tuple(misses or ())


@dataclass(frozen=True)
class _JudgedPort:
    """The kept port :func:`_judge_port` judges and :func:`_report_port_refusals` reports, built by :func:`_map_port`.

    Attributes:
        p: The raw port.
        direction: ``provide`` or ``require``, from the port's kind.
        interface: The interface the port is judged against, or ``None`` when none is known.
        with_queue_length: The queued elements whose com-spec states a queue length.
    """

    p: SwcPortInfo
    direction: _PortDirection
    interface: Interface | None
    with_queue_length: frozenset[str]


def _report_port_refusals(scope: PortScope, subject: _JudgedPort) -> None:
    """Report the combinations a kept port (*subject*) is imported with and ``check-model`` refuses.

    A component port's queued receiver element with no queue length, and a
    composition's port typed by a service interface.
    """
    skip_log = scope.skip_log
    if scope.interface_by_name is not None:
        for missing in queued_elements_without_queue_length(
            subject.p, subject.direction, subject.interface, subject.with_queue_length
        ):
            report_refused_combination(
                f"{subject.p.path}/{COM_SPEC_BLOCK['require']}", "QUEUED-RECEIVER-COM-SPEC", missing, skip_log
            )
    elif isinstance(subject.interface, (SRInterface, CSInterface)) and subject.interface.is_service:
        report_refused_combination(
            subject.p.path,
            "PROVIDED-INTERFACE-TREF" if subject.p.kind == "P-PORT-PROTOTYPE" else "REQUIRED-INTERFACE-TREF",
            SkipReason(
                f"composition port '{subject.p.name}' is typed by interface '{subject.interface.name}', which states "
                "IS-SERVICE true; the port is imported as the file states it, and the model is one "
                "check-model refuses (rule:composition.port-service-interface)",
                SkipCategory.EXPORT_DEFECT,
                StandardRule.NO_SERVICE_PORT_ON_A_COMPOSITION,
            ),
            skip_log,
        )


def _judge_port(
    scope: PortScope, subject: _JudgedPort, on_stub: bool, gated_inits: dict[str, _GatedInit]
) -> _PortJudgement:
    """Judge a kept port's (*subject*'s) com-specs and initial values, in the order their lines are recorded.

    On a stub its com-specs are held for the stub decision, or left to the late
    pass; on a mapped interface the com-spec losses come first
    (:func:`_report_port_com_specs`), then the initial values' lines
    (:func:`port_init_lines`), then the refused combinations
    (:func:`_report_port_refusals`).
    """
    init_radix: list[tuple[str, str]] = []
    init_equivalents: list[tuple[str, str]] = []
    init_labels: list[tuple[str, str, int]] = []
    held_com_specs: tuple[HeldComSpec, ...] = ()
    member_misses: tuple[ComSpecMemberMiss, ...] = ()
    late = False
    if on_stub:
        unresolved = required(scope.unresolved, "map_ports sets on_stub only with an unresolved policy")
        if unresolved.resolves_late:
            # Judged after the target is read, against its declared interface or as a stub's.
            late = True
        else:
            held_com_specs = hold_stub_com_specs(subject.p, subject.direction, unresolved, scope.skip_log)
    else:
        member_misses = _report_port_com_specs(scope, subject.p, subject.direction, subject.interface)
        init_radix, init_equivalents, init_labels = port_init_lines(
            subject.p,
            gated_inits,
            scope.skip_log,
            scope.unresolved,
            carries_com_specs=scope.interface_by_name is not None,
        )
        _report_port_refusals(scope, subject)
    return _PortJudgement(init_radix, init_equivalents, init_labels, held_com_specs, member_misses, late)


def _map_port(
    scope: PortScope,
    p: SwcPortInfo,
    ports: list[Port],
    seen_port_names: set[str],
    port_by_path: dict[str, PortOutcome],
) -> None:
    """One raw port of the owner: appended to *ports* when kept, indexed by path with what became of it either way."""
    skip_log = scope.skip_log
    if not p.name or not p.name.strip():
        # Port.name has no non-blank validator; a blank name would otherwise
        # crash ConnectorEndpoint validation in `map_compositions`.
        _skip_port(
            skip_log,
            port_by_path,
            p,
            blank_short_name("port has missing or blank SHORT-NAME"),
            effect="abort",
        )
        return
    if p.name in seen_port_names:
        # Two ports of one name under one owner share its name space:
        # `[constr_2508]`, unless the file is variant-rich.
        duplicate = duplicate_name_reason(
            f"duplicate port name '{p.name}' on SWC '{scope.owner_name}'", variant_rich=scope.variant_rich
        )
        _skip_port(skip_log, port_by_path, p, duplicate, effect="abort")
        return
    seen_port_names.add(p.name)
    if p.kind == "PR-PORT-PROTOTYPE":
        _skip_port(skip_log, port_by_path, p, not_supported(PR_PORT_SKIP_REASON), effect="abort")
        return
    resolved = _port_interface(scope, p, port_by_path)
    if resolved is None:
        return
    interface_name, on_stub = resolved
    direction: _PortDirection = "provide" if p.kind == "P-PORT-PROTOTYPE" else "require"
    interface_by_name = scope.interface_by_name
    known = interface_by_name if interface_by_name is not None else scope.report_interfaces or {}
    gated_inits = {} if on_stub else gated_port_inits(p, direction, known.get(interface_name), scope.port_inits)
    com_specs, with_queue_length = (
        port_com_specs(p, direction, interface_by_name.get(interface_name), gated_inits)
        if interface_by_name is not None
        else ([], frozenset())
    )
    port = Port(
        name=p.name,
        direction=direction,
        interface=interface_name,
        description=p.description,
        com_specs=com_specs,
        uuid=p.uuid,
    )
    ports.append(port)
    subject = _JudgedPort(p, direction, known.get(interface_name), with_queue_length)
    judged = _judge_port(scope, subject, on_stub, gated_inits)
    port_by_path.setdefault(
        p.path,
        PortOutcome(
            raw=p,
            port=port,
            skip=None,
            init_radix=tuple(judged.init_radix),
            init_equivalents=tuple(judged.init_equivalents),
            init_labels=tuple(judged.init_labels),
            held_com_specs=judged.held_com_specs,
            late=judged.late,
            member_misses=judged.member_misses,
        ),
    )
    # Committed here because the referrer is the port: both callers take every
    # refusal of the owning declaration before calling, so this port is kept.
    if scope.unresolved is not None:
        scope.unresolved.commit(p.path)


def map_ports(scope: PortScope, raw_ports: list[SwcPortInfo]) -> tuple[list[Port], dict[str, PortOutcome]]:
    """The `Port`s of one owner, in declaration order, and what became of every raw port by full path.

    The owner is a leaf APPLICATION-SW-COMPONENT-TYPE (`map_swcs`) or a
    composition's own boundary (`connectors.map_compositions`); the rules are
    identical for both. A PR-PORT-PROTOTYPE, a blank name, a duplicate name and
    an absent or unresolvable interface ref each skip that one port with a
    reason. Every raw port is indexed with its outcome, first outcome winning,
    because an access resolves a PORT-REF by exact path; a port claims its name
    **before** its kind and interface are decided, so a skipped port claims it
    too (a blank-named PR port is reported for its blank name).

    The *scope*'s ``chain_logs`` are searched, in order, for a skipped
    interface's own entry, so a port chained behind it inherits its category and rule.

    The *scope*'s ``interface_by_name`` is given by ``map_swcs`` alone (a
    composition's boundary port has no ``com_specs``); a composition's com-specs
    are judged against its ``report_interfaces``.

    The *scope*'s ``port_inits`` is required, never defaulted: a forgotten mapping would drop
    every port's own init value with no line. What is not carried (always, on a
    composition's port) is a line; a skipped port's skip entry covers it.
    """
    ports: list[Port] = []
    seen_port_names: set[str] = set()
    port_by_path: dict[str, PortOutcome] = {}
    for p in raw_ports:
        _map_port(scope, p, ports, seen_port_names, port_by_path)
    return ports, port_by_path
