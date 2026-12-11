"""The allocation experiment's projection of the model.

Each component type's partition and core, the freedom table, the link graph and its costing, and the
current state (:func:`project`, :func:`read_projection`).
"""

from __future__ import annotations

import functools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Literal, Protocol, TypeVar

from swcraft_tools.allocation.config import AllocationConfig, check_config_names
from swcraft_tools.data_description import DataDescription
from swcraft_tools.execution_budget import (
    Budget,
    parse_budget,
)
from swcraft_tools.model_state import ModelState, load_model_state
from swcraft_tools.resource_analysis import (
    ResourceAnalysis,
    analyze_resource_budgets,
    exact,
    is_core,
    runnable_utilization,
)
from swcraft_tools.safety import asil_rank
from swcraft_tools.scheduling_identity import SchedulingIdentities, identities_from
from swcraft_tools.schema import (
    BaseDataType,
    CallReturnedEvent,
    Composition,
    Connector,
    Core,
    CSInterface,
    DataElement,
    DataEvent,
    ExternalDataType,
    ExternalInterface,
    ImplementationArrayDataType,
    ImplementationRecordDataType,
    InitEvent,
    Interface,
    MappingSet,
    Memory,
    OperationEvent,
    Partition,
    PointerDataType,
    ReferenceDataType,
    Runnable,
    SRInterface,
    SWComponent,
    Task,
    TimingEvent,
    ValueDataType,
)
from swcraft_tools.validator import component_ends, effective_asil_levels

# ---------------------------------------------------------------------------
# Placement
# ---------------------------------------------------------------------------

#: The status of a component no move is offered for -- why is each entry of its ``reasons``.
NOT_FREE_UNDEFINED_WALK = SchedulingIdentities.undefined_reason
NOT_FREE_PLACED_NOWHERE = "placed nowhere (no occurrence below the root composition)"
NOT_FREE_EXTERNAL = "an external component stub"
NOT_FREE_NO_RUNNABLE = "declares no runnable, so it runs in no partition"
NOT_FREE_TWO_PARTITIONS = "its runnables run in tasks of more than one partition"
NOT_FREE_NO_TASKED_RUNNABLE = (
    "no runnable runs in a task, so its partition is not established (initialization and server runnables only)"
)
#: The data gaps among the reasons: the move is refused for want of a declaration, not by the model.
DATA_GAP_PREFIX = "data gap: "


def _placed_n_times(count: int) -> str:
    return f"placed {count} times (a move takes a component placed exactly once)"


def _runnable_in_no_task(runnable: str) -> str:
    return f"runnable '{runnable}' runs in no task"


def _server_in_no_task(runnable: str) -> str:
    return (
        f"server runnable '{runnable}' runs in its callers' tasks (a direct call), "
        "whose cost the experiment does not model"
    )


def _initialization_in_task(runnable: str, task: str) -> str:
    return (
        f"initialization runnable '{runnable}' runs in task '{task}'; moving an initialization mapping is not modelled"
    )


def _server_in_task(runnable: str, task: str) -> str:
    return (
        f"server runnable '{runnable}' runs in task '{task}' at its callers' rate, which the experiment does not model"
    )


def _data_received_in_task(runnable: str, task: str) -> str:
    return (
        f"data-received runnable '{runnable}' runs in task '{task}' at its data's arrival rate, "
        "which the model does not hold"
    )


def _call_returned_in_task(runnable: str, task: str) -> str:
    return (
        f"call-returned runnable '{runnable}' runs in task '{task}' when an asynchronous call returns, "
        "at a rate the model does not hold"
    )


def _initialization_assumption(component: str, runnable: str) -> str:
    return (
        f"initialization runnable '{runnable}' of '{component}' runs in no task: activated once at start "
        "(`Rte_Init` or an initialization task), outside the steady-state load"
    )


def _runnable_without_timing(runnable: str) -> str:
    return f"runnable '{runnable}' has no timing event, so its period is not defined"


def _runnable_without_cost(runnable: str) -> str:
    return f"{DATA_GAP_PREFIX}runnable '{runnable}' declares no wcet"


def _task_without_budget(task: str) -> str:
    return f"{DATA_GAP_PREFIX}task '{task}' declares no budget (wcet)"


@dataclass(frozen=True)
class RunnablePlacement:
    """One runnable of a component, in the task that runs it."""

    runnable: str
    task: str
    #: The task's period, seconds -- the period the runnable runs at, and the one its target task must share.
    period: float
    #: The runnable's declared ``wcet``, parsed; ``None`` without one.
    budget: Budget | None
    #: The runnable's declared ``wcet_type``; ``None`` without a budget.
    wcet_type: Literal["gross", "net"] | None
    #: ``runnable_utilization(budget, period)``, or ``None`` without a declared budget.
    share: Fraction | None


@dataclass(frozen=True)
class ComponentPlacement:
    """One component type: where it runs, its effective level, and whether it is free to move."""

    component: str
    #: The effective ASIL (``validator.effective_asil_levels``: ``QM`` when nothing rates it).
    level: str
    #: The partition its task-mapped runnables run in, or ``None`` when that is not established.
    partition: str | None
    core: str | None
    #: The runnables a move carries and the share counts: initialization and server runnables are never among them.
    runnables: tuple[RunnablePlacement, ...]
    #: Why the component is not free; empty when it is.
    reasons: tuple[str, ...]
    #: The assumptions the placement made -- an initialization runnable in no task -- reported, never a reason.
    assumptions: tuple[str, ...]

    @property
    def free(self) -> bool:
        return not self.reasons

    @property
    def share(self) -> Fraction:
        """The sum of the runnables' declared shares (exact)."""
        return sum((r.share for r in self.runnables if r.share is not None), Fraction(0))


# ---------------------------------------------------------------------------
# The freedom table
# ---------------------------------------------------------------------------

CLASS_HARD = "hard"
CLASS_SAFETY = "needs a safety decision"
CLASS_REMOVABLE = "removable"
CLASS_LOCKED = "locked"
ADMISSIBLE = "admissible"

#: The row's class is the highest of its reasons' by this order: what a hardware
#: change would open is never offered as an edit of the experiment.
CLASS_PRECEDENCE: tuple[str, ...] = (CLASS_HARD, CLASS_SAFETY, CLASS_REMOVABLE, CLASS_LOCKED)


@dataclass(frozen=True)
class Reason:
    """One reason a target partition is not admissible, with what would open it."""

    klass: str
    #: The model rule the move would break, or ``None`` for a condition of the experiment's own.
    rule: str | None
    text: str
    opens: str


@dataclass(frozen=True)
class TargetRow:
    """One other partition, for one free component."""

    partition: str
    core: str | None
    reasons: tuple[Reason, ...]
    #: Runnable -> the task it would join (the first by name of the period, with a budget).
    target_tasks: Mapping[str, str]
    #: The partition declares no ``asil``: admissible for level purposes, listed as an assumption.
    unrated: bool

    @property
    def klass(self) -> str:
        if not self.reasons:
            return ADMISSIBLE
        present = {reason.klass for reason in self.reasons}
        return next(klass for klass in CLASS_PRECEDENCE if klass in present)

    @property
    def admissible(self) -> bool:
        return not self.reasons


@dataclass(frozen=True)
class FreedomRow:
    """One component of the table: its placement and, when it is free, every other partition."""

    placement: ComponentPlacement
    targets: tuple[TargetRow, ...]

    def target(self, partition: str) -> TargetRow:
        return next(row for row in self.targets if row.partition == partition)

    @property
    def domain(self) -> tuple[str, ...]:
        """The partitions the search may place the component in: its own, then the admissible ones, by name."""
        if self.placement.partition is None or not self.placement.free:
            return ()
        return (self.placement.partition, *(row.partition for row in self.targets if row.admissible))


# ---------------------------------------------------------------------------
# The link graph
# ---------------------------------------------------------------------------

UNSIZED_SHAPE = "unsized (a type shape the projection does not size)"
UNSIZED_NO_MAPPING = "unsized (no implementation mapping)"
UNSIZED_UNDECLARED = "unsized (the type is not declared)"
UNSIZED_EXTERNAL_INTERFACE = "unsized (the interface is an external stub)"
FREQUENCY_NOT_ESTABLISHED = (
    "frequency not established (no writer and no runnable of the sending component with a timing event)"
)


def _end_not_established(component: str, why: str) -> str:
    return f"the partition of '{component}' is not established ({why})"


@dataclass(frozen=True)
class Link:
    """One data element of one sender-receiver connection between two components."""

    connector: str
    sender: str
    sender_port: str
    receiver: str
    receiver_port: str
    interface: str
    element: str
    #: The logical size in bits, or ``None`` when unsized.
    size_bits: int | None
    #: The link's period in seconds (the shortest of its writers'), or ``None``.
    period: float | None
    #: No runnable of the sender with a timing event writes the element: the period is the sender's shortest
    #: timing event's.
    estimated: bool
    #: Why the link is excluded from the objective; empty for a costed link.
    exclusions: tuple[str, ...]

    @property
    def costed(self) -> bool:
        return not self.exclusions

    @property
    def size(self) -> Fraction | None:
        """Bytes, exactly: the bits over eight, never rounded."""
        return None if self.size_bits is None else Fraction(self.size_bits, 8)

    @property
    def frequency(self) -> Fraction | None:
        """Hz, exactly: one over the period taken as its shortest decimal (``resource_analysis.exact``)."""
        return None if self.period is None else 1 / exact(self.period)

    @property
    def cost(self) -> Fraction:
        """``size x frequency`` in bytes x Hz; zero for an excluded link (it is never costed)."""
        if not self.costed or self.size is None or self.frequency is None:
            return Fraction(0)
        return self.size * self.frequency


@dataclass(frozen=True)
class CallLink:
    """One ``calls`` entry of a client runnable on a client-server connection: counted, never costed."""

    connector: str
    client: str
    client_port: str
    runnable: str
    operation: str
    server: str
    server_port: str
    exclusions: tuple[str, ...]

    @property
    def counted(self) -> bool:
        return not self.exclusions


# ---------------------------------------------------------------------------
# The current state, and the projection
# ---------------------------------------------------------------------------


#: The enforcement under which a core's threshold is a constraint of the search; every other is reported only.
ENFORCEMENT_STRICT = "strict"


@dataclass(frozen=True)
class CoreLoad:
    """One core's load and threshold, ``analyze_resource_budgets``' exact figures."""

    core: str
    enforcement: str
    load: Fraction
    threshold: Fraction

    @property
    def breached(self) -> bool:
        return self.load > self.threshold

    @property
    def advisory_breached(self) -> bool:
        """Over its threshold on a core that is not :data:`ENFORCEMENT_STRICT`: reported, never constrained."""
        return self.enforcement != ENFORCEMENT_STRICT and self.breached


@dataclass(frozen=True)
class Projection:
    """Everything the search and the report read about the model, computed once."""

    #: Partition -> its core's name (``None`` when the core does not resolve), every partition by name.
    partitions: Mapping[str, str | None]
    table: tuple[FreedomRow, ...]
    links: tuple[Link, ...]
    calls: tuple[CallLink, ...]
    #: Every core's load and threshold now; the volume and the calls now are :attr:`current_volume` and
    #: :attr:`current_calls`.
    loads: tuple[CoreLoad, ...]
    #: Every data gap and assumption the projection met, in a stable order.
    data_gaps: tuple[str, ...]
    #: The occurrences the placement was derived through, kept for the per-candidate copies.
    identities: SchedulingIdentities

    def row(self, component: str) -> FreedomRow:
        return next(row for row in self.table if row.placement.component == component)

    @property
    def placements(self) -> dict[str, ComponentPlacement]:
        """Component -> its placement."""
        return {row.placement.component: row.placement for row in self.table}

    @functools.cached_property
    def sets(self) -> LinkSets:
        """The costed links split by the domains (:func:`link_sets`), computed once."""
        return link_sets(self)

    @property
    def current_volume(self) -> Fraction:
        """The inter-partition volume now, bytes x Hz: ``C0`` plus the VARIABLE links that cross."""
        return self.sets.objective({})

    @property
    def current_calls(self) -> int:
        """The counted ``calls`` entries whose two ends run in different partitions now."""
        return crossing_calls(self, self.sets, {})


# ---------------------------------------------------------------------------
# Building the projection
# ---------------------------------------------------------------------------


class _Named(Protocol):
    @property
    def name(self) -> str: ...


_N = TypeVar("_N", bound=_Named)


def _first_by_name(elements: Sequence[_N]) -> dict[str, _N]:
    index: dict[str, _N] = {}
    for element in elements:
        index.setdefault(element.name, element)
    return index


def _timing_period(runnable: Runnable) -> float | None:
    """The shortest of the runnable's timing events' periods, or ``None`` without one."""
    periods = [event.period for event in runnable.events if isinstance(event, TimingEvent)]
    return min(periods, key=exact) if periods else None


RunnableKind = Literal["periodic", "initialization", "server", "data-received", "call-returned", "event-less"]


def runnable_kind(runnable: Runnable) -> RunnableKind:
    """The runnable's kind, read from its events with ``isinstance``.

    *periodic*: at least one ``TimingEvent``; *initialization*: at least one
    event and every event an ``InitEvent``; *server*: no ``TimingEvent`` and at
    least one ``OperationEvent`` (an ``InitEvent``, a ``DataEvent`` or a
    ``CallReturnedEvent`` beside it does not change the class); *data-received*:
    no ``TimingEvent``, no ``OperationEvent`` and at least one ``DataEvent`` (an
    ``InitEvent`` or a ``CallReturnedEvent`` beside it does not change the
    class); *call-returned*: no ``TimingEvent``, ``OperationEvent`` or
    ``DataEvent`` and at least one ``CallReturnedEvent`` (an ``InitEvent``
    beside it does not change the class); *event-less*: no event at all. A new
    event kind would fall into *event-less* undecided, so it must be classified
    here before it is relied on.
    """
    events = runnable.events
    if any(isinstance(event, TimingEvent) for event in events):
        return "periodic"
    if events and all(isinstance(event, InitEvent) for event in events):
        return "initialization"
    if any(isinstance(event, OperationEvent) for event in events):
        return "server"
    if any(isinstance(event, DataEvent) for event in events):
        return "data-received"
    if any(isinstance(event, CallReturnedEvent) for event in events):
        return "call-returned"
    return "event-less"


@dataclass(frozen=True)
class _RunnablesOfAComponent:
    """What :func:`_runnable_placements` reads from one component's runnables."""

    #: The periodic and event-less runnables in a task, the ones the share counts (a move carries periodic only).
    placed: tuple[RunnablePlacement, ...]
    #: The partitions the tasks of every task-mapped runnable name (every task, in order).
    partition_names: tuple[str, ...]
    #: A runnable in no task, an initialization, server, data-received or call-returned runnable the experiment
    #: does not model, the data gaps.
    reasons: tuple[str, ...]
    assumptions: tuple[str, ...]
    #: Whether every periodic, data-received, call-returned or event-less runnable runs in a task.
    runs_in_tasks: bool
    #: Whether any runnable runs in a task at all.
    any_in_task: bool


def _runnable_placements(swc: SWComponent, running: Mapping[tuple[str, str], list[Task]]) -> _RunnablesOfAComponent:
    """Each runnable of *swc* in the first task that runs it.

    An initialization or server runnable in no task neither erases nor
    establishes the partition; the caller decides the component-level case of
    no runnable in a task. A data-received or call-returned runnable needs a
    task, as a periodic one does: in no task it is a *runnable in no task*; in a
    task it is never moved and never costed, as a server is.
    """
    placed: list[RunnablePlacement] = []
    partition_names: list[str] = []
    reasons: list[str] = []
    assumptions: list[str] = []
    runs_in_tasks = True
    any_in_task = False
    for runnable in swc.runnables:
        kind = runnable_kind(runnable)
        in_tasks = running.get((swc.name, runnable.name), [])
        if not in_tasks:
            if kind == "initialization":
                assumptions.append(_initialization_assumption(swc.name, runnable.name))
            elif kind == "server":
                reasons.append(_server_in_no_task(runnable.name))
            else:
                reasons.append(_runnable_in_no_task(runnable.name))
                runs_in_tasks = False
            continue
        any_in_task = True
        task = in_tasks[0]
        partition_names.extend(t.partition for t in in_tasks)
        # Never moved, never costed.
        unmodelled = kind in ("initialization", "server", "data-received", "call-returned")
        if kind == "initialization":
            reasons.append(_initialization_in_task(runnable.name, task.name))
        elif kind == "server":
            reasons.append(_server_in_task(runnable.name, task.name))
        elif kind == "data-received":
            reasons.append(_data_received_in_task(runnable.name, task.name))
        elif kind == "call-returned":
            reasons.append(_call_returned_in_task(runnable.name, task.name))
        else:
            if kind == "event-less":
                reasons.append(_runnable_without_timing(runnable.name))
            if runnable.wcet is None:
                reasons.append(_runnable_without_cost(runnable.name))
        for each in in_tasks:
            if each.wcet is None and _task_without_budget(each.name) not in reasons:
                reasons.append(_task_without_budget(each.name))
        if unmodelled:
            continue
        budget = None if runnable.wcet is None else parse_budget(runnable.wcet)
        share = None if budget is None else runnable_utilization(budget, task.period)
        placed.append(RunnablePlacement(runnable.name, task.name, task.period, budget, runnable.wcet_type, share))
    return _RunnablesOfAComponent(
        tuple(placed), tuple(partition_names), tuple(reasons), tuple(assumptions), runs_in_tasks, any_in_task
    )


@dataclass(frozen=True)
class _ProjectionInputs:
    """The hardware, the levels and the experiment three projection readers take beside the components and tasks.

    Each reads its own subset: :func:`_placements` the identities, partitions, cores and levels;
    :func:`_target_row` the cores, memories and experiment; :func:`_task_level_reasons` the identities and levels.
    """

    partitions: Mapping[str, Partition]
    cores: Mapping[str, Core]
    memories: Mapping[str, Memory]
    identities: SchedulingIdentities
    levels: Mapping[str, str]
    experiment: AllocationConfig


def _placements(
    swcs: Sequence[SWComponent], tasks: Sequence[Task], inputs: _ProjectionInputs
) -> dict[str, ComponentPlacement]:
    # (component, runnable) -> the tasks running it, in task-name order.
    running: dict[tuple[str, str], list[Task]] = {}
    for task in sorted(tasks, key=lambda t: t.name):
        for ref in task.runnables:
            component = inputs.identities.type_of(ref.swc, ref.instance)
            if component is None:
                continue
            bucket = running.setdefault((component, ref.runnable), [])
            if task not in bucket:
                bucket.append(task)
    placements = inputs.identities.placements
    answer: dict[str, ComponentPlacement] = {}
    for swc in sorted(swcs, key=lambda s: s.name):
        if swc.name in answer:
            continue  # a duplicate name: check-model refuses the model first
        reasons: list[str] = []
        established = True
        if swc.external:
            reasons.append(NOT_FREE_EXTERNAL)
            established = False
        elif placements is None:
            reasons.append(NOT_FREE_UNDEFINED_WALK)
            established = False
        elif swc.name not in placements:
            reasons.append(NOT_FREE_PLACED_NOWHERE)
            established = False
        elif placements[swc.name].count > 1:
            reasons.append(_placed_n_times(placements[swc.name].count))
            established = False
        if not swc.runnables and not swc.external:
            reasons.append(NOT_FREE_NO_RUNNABLE)
            established = False
        of_runnables = _runnable_placements(swc, running)
        reasons.extend(of_runnables.reasons)
        if swc.runnables and not of_runnables.any_in_task and of_runnables.runs_in_tasks and not swc.external:
            # Every runnable is an initialization or server runnable in no task: no partition evidence at all.
            reasons.append(NOT_FREE_NO_TASKED_RUNNABLE)
        established = established and of_runnables.runs_in_tasks
        distinct = list(dict.fromkeys(of_runnables.partition_names))
        if len(distinct) > 1:
            reasons.append(NOT_FREE_TWO_PARTITIONS)
            established = False
        partition = distinct[0] if established and len(distinct) == 1 else None
        core = None
        if partition is not None:
            element = inputs.partitions.get(partition)
            if element is not None and element.core in inputs.cores:
                core = element.core
        answer[swc.name] = ComponentPlacement(
            component=swc.name,
            level=inputs.levels.get(swc.name, "QM"),
            partition=partition,
            core=core,
            runnables=of_runnables.placed,
            reasons=tuple(reasons),
            assumptions=of_runnables.assumptions,
        )
    return answer


def _task_levels(task: Task, identities: SchedulingIdentities, levels: Mapping[str, str]) -> dict[str, str]:
    """Component -> effective level, for every component *task* runs."""
    answer: dict[str, str] = {}
    for ref in task.runnables:
        component = identities.type_of(ref.swc, ref.instance)
        if component is not None:
            answer.setdefault(component, levels.get(component, "QM"))
    return answer


def _hard_reasons(level: str, core: Core | None, budgeted: Sequence[Memory]) -> list[Reason]:
    """*hard*: what only a change of hardware would open -- the core's capability, a memory it cannot reach."""
    reasons: list[Reason] = []
    if core is None:
        return reasons
    # The core's capability -- CARMA's own condition, not a model rule.
    if core.asil_capability is not None and asil_rank(core.asil_capability) < asil_rank(level):
        reasons.append(
            Reason(
                CLASS_HARD,
                None,
                f"core '{core.name}' is declared able to host ASIL {core.asil_capability}, "
                f"below the component's ASIL {level}",
                "a change of hardware or of the allocation of requirements",
            )
        )
    for memory in budgeted:
        if core.name not in memory.accessible:
            reasons.append(
                Reason(
                    CLASS_HARD,
                    "rule:hardware.unreachable-memory",
                    f"memory '{memory.name}', which the component budgets, is not accessible from core '{core.name}'",
                    "re-placing the budget -- a separate change",
                )
            )
    return reasons


def _partition_level_reasons(level: str, partition: Partition, budgeted: Sequence[Memory]) -> list[Reason]:
    """*needs a safety decision*: the partition's level against the component's, rated partitions only."""
    reasons: list[Reason] = []
    if partition.asil is None:
        return reasons
    rank = asil_rank(level)
    declared = asil_rank(partition.asil)
    if declared < rank:
        reasons.append(
            Reason(
                CLASS_SAFETY,
                "rule:safety.component-above-partition",
                f"partition '{partition.name}' is rated ASIL {partition.asil}, below the component's ASIL {level}",
                "a new partition at that level -- content is chosen for a level, a level is never raised to fit",
            )
        )
    elif declared > rank and not partition.coexistence:
        reasons.append(
            Reason(
                CLASS_SAFETY,
                "rule:safety.component-below-partition",
                f"partition '{partition.name}' is rated ASIL {partition.asil}, above the component's "
                f"ASIL {level}, and declares no coexistence argument",
                "the partition's coexistence argument -- never proposed here",
            )
        )
    for memory in budgeted:
        if memory.asil_capability is not None and asil_rank(memory.asil_capability) < declared:
            reasons.append(
                Reason(
                    CLASS_SAFETY,
                    "rule:safety.partition-memory-below-level",
                    f"memory '{memory.name}', which the component budgets, is declared able to host "
                    f"ASIL {memory.asil_capability}, below the partition's ASIL {partition.asil}",
                    "raising the memory's capability or dropping the budget -- a separate change",
                )
            )
    return reasons


def _removable_reasons(
    placement: ComponentPlacement, partition_name: str, tasks: Sequence[Task]
) -> tuple[list[Reason], dict[str, str]]:
    """*removable*: a task of each runnable's period, declaring a budget, among the partition's *tasks*.

    Returns the reasons and runnable -> the task it would join (the first by
    name of its period with a budget).
    """
    target_tasks: dict[str, str] = {}
    missing: list[float] = []
    for runnable in placement.runnables:
        period = exact(runnable.period)
        candidates = [task for task in tasks if task.wcet is not None and exact(task.period) == period]
        if not candidates:
            if runnable.period not in missing:
                missing.append(runnable.period)
            continue
        target_tasks[runnable.runnable] = min(candidates, key=lambda t: t.name).name
    reasons = [
        Reason(
            CLASS_REMOVABLE,
            None,
            f"partition '{partition_name}' has no task of period {period_value} s declaring a budget",
            "declaring the task, or its budget",
        )
        for period_value in missing
    ]
    return reasons, target_tasks


def _task_level_reasons(
    component: str,
    level: str,
    tasks: Sequence[Task],
    target_tasks: Mapping[str, str],
    inputs: _ProjectionInputs,
) -> list[Reason]:
    """*needs a safety decision*: a target task that would mix levels without its argument."""
    rank = asil_rank(level)
    by_task = {task.name: task for task in tasks}
    reasons: list[Reason] = []
    for task_name in dict.fromkeys(target_tasks.values()):
        task = by_task[task_name]
        if task.coexistence:
            continue
        others = {
            name: other
            for name, other in _task_levels(task, inputs.identities, inputs.levels).items()
            if name != component
        }
        mixed = sorted(name for name, other in others.items() if asil_rank(other) != rank)
        if mixed:
            named = ", ".join(f"'{name}' (ASIL {others[name]})" for name in mixed)
            reasons.append(
                Reason(
                    CLASS_SAFETY,
                    "rule:safety.task-mixed-asil",
                    f"task '{task.name}' runs {named}, of another level than the component's ASIL {level}, "
                    "and declares no coexistence argument",
                    "the task's coexistence argument -- never proposed here",
                )
            )
    return reasons


def _locked_reasons(component: str, partition_name: str, experiment: AllocationConfig) -> list[Reason]:
    """*locked*: the experiment's own -- ``locked`` and ``allowed_partitions``."""
    reasons: list[Reason] = []
    if component in experiment.constraints.locked:
        reasons.append(
            Reason(CLASS_LOCKED, None, "the component is named in the experiment's locked", "editing the experiment")
        )
    allowed = experiment.constraints.allowed_partitions.get(component)
    if allowed is not None and partition_name not in allowed:
        reasons.append(
            Reason(
                CLASS_LOCKED,
                None,
                "the partition is outside the experiment's allowed_partitions for the component",
                "editing the experiment",
            )
        )
    return reasons


def _target_row(
    swc: SWComponent,
    placement: ComponentPlacement,
    partition: Partition,
    tasks_in: Mapping[str, list[Task]],
    inputs: _ProjectionInputs,
) -> TargetRow:
    """One other *partition* for the free component *swc*: every reason, one family at a time.

    The reasons are listed in the order the families are asked -- hard, the
    partition's level, removable, the target tasks' levels, locked -- and the
    row's class is the highest of theirs by :data:`CLASS_PRECEDENCE`, not the
    first listed.
    """
    level = placement.level
    budgeted = [inputs.memories[name] for name, budget in swc.memory.items() if budget != 0 and name in inputs.memories]
    tasks = tasks_in.get(partition.name, [])
    removable, target_tasks = _removable_reasons(placement, partition.name, tasks)
    reasons = [
        *_hard_reasons(level, inputs.cores.get(partition.core), budgeted),
        *_partition_level_reasons(level, partition, budgeted),
        *removable,
        *_task_level_reasons(swc.name, level, tasks, target_tasks, inputs),
        *_locked_reasons(swc.name, partition.name, inputs.experiment),
    ]
    return TargetRow(
        partition=partition.name,
        core=partition.core if partition.core in inputs.cores else None,
        reasons=tuple(reasons),
        target_tasks=target_tasks,
        unrated=partition.asil is None,
    )


def _size_bits(name: str | None, data: DataDescription, seen: frozenset[str] = frozenset()) -> tuple[int | None, str]:
    """The logical size in bits of the implementation type *name*, or ``(None, reason)``.

    Five shapes are sized and no other: a base type (reached as a value type's
    ``base``) its ``size``; a value type its base's; a reference type its
    base's; an implementation record the sum of its elements; an
    implementation array ``length x element``.
    """
    if name is None or name in seen:
        return None, UNSIZED_UNDECLARED
    element = data.implementation(name)
    if element is None:
        return None, UNSIZED_UNDECLARED
    seen = seen | {name}
    if isinstance(element, ValueDataType):
        base = data.base(element.base)
        if base is None:
            return None, UNSIZED_UNDECLARED
        assert isinstance(base, BaseDataType)  # the base_types layer holds base types and nothing else
        return base.size, ""
    if isinstance(element, ReferenceDataType):
        return _size_bits(element.base, data, seen)
    if isinstance(element, ImplementationRecordDataType):
        total = 0
        for member in element.elements:
            bits, reason = _size_bits(member.type, data, seen)
            if bits is None:
                return None, reason
            total += bits
        return total, ""
    if isinstance(element, ImplementationArrayDataType):
        bits, reason = _size_bits(element.element_type, data, seen)
        return (None, reason) if bits is None else (element.length * bits, "")
    if isinstance(element, (PointerDataType, ExternalDataType)):
        # The same answer as the fall-through, kept so the two kinds are read explicitly.
        return None, UNSIZED_SHAPE
    return None, UNSIZED_SHAPE


def _element_size(
    element: DataElement, sender: SWComponent, data: DataDescription, mapping_sets: Mapping[str, MappingSet]
) -> tuple[int | None, str]:
    """The data element's logical size in bits, sized through its implementation type."""
    if element.implementation_type is not None:
        return _size_bits(element.implementation_type, data)
    mapped = {
        entry.implementation
        for set_name in sender.data_type_mappings
        if (mapping_set := mapping_sets.get(set_name)) is not None
        for entry in mapping_set.maps
        if entry.application == element.application_type
    }
    if len(mapped) != 1:
        return None, UNSIZED_NO_MAPPING
    return _size_bits(next(iter(mapped)), data)


def _link_period(sender: SWComponent, port: str, element: str) -> tuple[float | None, bool]:
    """The link's period and whether it is estimated: the shortest writer's, else the sender's shortest timing."""
    writers = [
        period
        for runnable in sender.runnables
        if any(entry.port == port and entry.element == element for entry in runnable.writes)
        and (period := _timing_period(runnable)) is not None
    ]
    if writers:
        return min(writers, key=exact), False
    timings = [period for runnable in sender.runnables if (period := _timing_period(runnable)) is not None]
    if timings:
        return min(timings, key=exact), True
    return None, False


def _end_exclusion(placement: ComponentPlacement | None, component: str) -> str | None:
    if placement is None:
        return _end_not_established(component, "the component is not declared")
    if placement.partition is not None:
        return None
    structural = [reason for reason in placement.reasons if not reason.startswith(DATA_GAP_PREFIX)]
    return _end_not_established(component, "; ".join(structural) or "no partition")


@dataclass(frozen=True)
class _Ends:
    """One provider / requirer pairing of a connector's two ends, by name, with what excludes them."""

    connector: str
    provider: str
    provider_port: str
    requirer: str
    requirer_port: str
    #: Why an end's partition is not established: every link and call through these ends is excluded for each.
    exclusions: tuple[str, ...]


def _call_links(ends: _Ends, client: SWComponent) -> list[CallLink]:
    """Every ``calls`` entry of the *client*'s runnables through its port of *ends*: counted, never costed."""
    return [
        CallLink(
            connector=ends.connector,
            client=client.name,
            client_port=ends.requirer_port,
            runnable=runnable.name,
            operation=call.operation,
            server=ends.provider,
            server_port=ends.provider_port,
            exclusions=ends.exclusions,
        )
        for runnable in client.runnables
        for call in runnable.calls
        if call.port == ends.requirer_port
    ]


@dataclass(frozen=True)
class _LinkTables:
    """The lookups the link graph reads: components, compositions, interfaces and the data description."""

    swc_map: Mapping[str, SWComponent]
    composition_map: Mapping[str, Composition]
    interfaces: Mapping[str, Interface]
    data: DataDescription
    mapping_sets: Mapping[str, MappingSet]


def _data_links(
    ends: _Ends,
    sender: SWComponent,
    interface: str,
    elements: Sequence[tuple[str, DataElement | None]],
    tables: _LinkTables,
) -> list[Link]:
    """One link per data element of *interface*, sized and timed through *sender* (``None``: an external stub's)."""
    links: list[Link] = []
    for element_name, element in elements:
        exclusions = list(ends.exclusions)
        if element is None:
            bits, size_reason = None, UNSIZED_EXTERNAL_INTERFACE
        else:
            bits, size_reason = _element_size(element, sender, tables.data, tables.mapping_sets)
        if bits is None:
            exclusions.append(size_reason)
        period, estimated = _link_period(sender, ends.provider_port, element_name)
        if period is None:
            exclusions.append(FREQUENCY_NOT_ESTABLISHED)
        links.append(
            Link(
                connector=ends.connector,
                sender=ends.provider,
                sender_port=ends.provider_port,
                receiver=ends.requirer,
                receiver_port=ends.requirer_port,
                interface=interface,
                element=element_name,
                size_bits=bits,
                period=period,
                estimated=estimated,
                exclusions=tuple(exclusions),
            )
        )
    return links


def _links(
    connectors: Sequence[Connector], tables: _LinkTables, placements: Mapping[str, ComponentPlacement]
) -> tuple[list[Link], list[CallLink]]:
    links: list[Link] = []
    calls: list[CallLink] = []
    for connector in sorted(connectors, key=lambda c: c.name):
        for left, left_port in component_ends(connector.from_, tables.swc_map, tables.composition_map):
            for right, right_port in component_ends(connector.to, tables.swc_map, tables.composition_map):
                if left_port.direction == "provide" and right_port.direction == "require":
                    provider, provider_port, requirer, requirer_port = left, left_port, right, right_port
                elif left_port.direction == "require" and right_port.direction == "provide":
                    provider, provider_port, requirer, requirer_port = right, right_port, left, left_port
                else:
                    continue  # two ends of one direction: the connector rules' finding
                if provider.name == requirer.name:
                    continue  # a link within one component never crosses and costs nothing
                interface = tables.interfaces.get(provider_port.interface or "")
                ends = _Ends(
                    connector=connector.name,
                    provider=provider.name,
                    provider_port=provider_port.name,
                    requirer=requirer.name,
                    requirer_port=requirer_port.name,
                    exclusions=tuple(
                        exclusion
                        for component in (provider.name, requirer.name)
                        if (exclusion := _end_exclusion(placements.get(component), component)) is not None
                    ),
                )
                if isinstance(interface, CSInterface):
                    calls.extend(_call_links(ends, requirer))
                elif isinstance(interface, SRInterface):
                    elements = [(element.name, element) for element in interface.data_elements]
                    links.extend(_data_links(ends, provider, interface.name, elements, tables))
                elif isinstance(interface, ExternalInterface):
                    external = [(name, None) for name in interface.data_elements]
                    links.extend(_data_links(ends, provider, interface.name, external, tables))
    return links, calls


def project(state: ModelState, analysis: ResourceAnalysis, experiment: AllocationConfig) -> Projection:
    """The placement, the freedom table, the link graph and the current state of the model *state* holds.

    *analysis* is ``analyze_resource_budgets`` of the same model (the loads are
    its figures, never recomputed here); *experiment* supplies ``locked`` and
    ``allowed_partitions``, the table's *locked* class. Everything is built from
    sorted inputs -- components, partitions, tasks and connectors by name -- so
    identical inputs give an identical projection.
    """
    swcs = list(state["swc"])
    swc_map = _first_by_name(swcs)
    tasks = sorted(state["tasks"], key=lambda t: t.name)
    hardware = state["hardware"]
    first_hardware = _first_by_name(hardware)
    partitions: dict[str, Partition] = {
        name: element for name, element in sorted(first_hardware.items()) if isinstance(element, Partition)
    }
    cores: dict[str, Core] = {name: element for name, element in first_hardware.items() if isinstance(element, Core)}
    memories: dict[str, Memory] = {
        name: element for name, element in first_hardware.items() if isinstance(element, Memory)
    }
    compositions: list[Composition] = list(state["compositions"])
    identities = identities_from(compositions)
    levels = effective_asil_levels(swcs, state["requirements"])
    inputs = _ProjectionInputs(
        partitions=partitions,
        cores=cores,
        memories=memories,
        identities=identities,
        levels=levels,
        experiment=experiment,
    )
    placements = _placements(swcs, tasks, inputs)

    tasks_in: dict[str, list[Task]] = {}
    for task in tasks:
        tasks_in.setdefault(task.partition, []).append(task)

    table: list[FreedomRow] = []
    gaps: list[str] = []
    for name, placement in placements.items():
        targets: list[TargetRow] = []
        if placement.free:
            for partition in partitions.values():
                if partition.name == placement.partition:
                    continue
                targets.append(_target_row(swc_map[name], placement, partition, tasks_in, inputs))
        table.append(FreedomRow(placement, tuple(targets)))
        for reason in placement.reasons:
            gaps.append(f"component '{name}' is not free: {reason}")
        gaps.extend(placement.assumptions)
        for row in targets:
            if row.admissible and row.unrated:
                gaps.append(f"moving '{name}' into partition '{row.partition}' is admissible: an unrated partition")

    data = DataDescription([*state["application_types"], *state["implementation_types"], *state["base_types"]])
    mapping_sets: dict[str, MappingSet] = _first_by_name(state["mapping_sets"])
    interfaces: dict[str, Interface] = _first_by_name(state["interfaces"])
    composition_map = _first_by_name(compositions)
    tables = _LinkTables(
        swc_map=swc_map,
        composition_map=composition_map,
        interfaces=interfaces,
        data=data,
        mapping_sets=mapping_sets,
    )
    links, calls = _links(state["connectors"], tables, placements)
    for link in links:
        label = f"link '{link.sender}.{link.sender_port}' -> '{link.receiver}.{link.receiver_port}' ({link.element})"
        for exclusion in link.exclusions:
            gaps.append(f"{label} is excluded: {exclusion}")
        if link.costed and link.estimated:
            gaps.append(
                f"{label}: frequency estimated (no runnable of the sender with a timing event writes the element)"
            )
    for call in calls:
        for exclusion in call.exclusions:
            gaps.append(
                f"call '{call.client}.{call.runnable}' -> '{call.server}' ({call.operation}) "
                f"is not counted: {exclusion}"
            )

    return Projection(
        partitions={name: (p.core if p.core in cores else None) for name, p in partitions.items()},
        table=tuple(table),
        links=tuple(links),
        calls=tuple(calls),
        loads=loads_of(analysis),
        data_gaps=tuple(gaps),
        identities=identities,
    )


def read_projection(
    model_root: str | Path, experiment: AllocationConfig, state: ModelState | None = None
) -> Projection:
    """:func:`project` over the model under *model_root*, its names checked first (:func:`check_config_names`).

    *state* is the model already loaded from *model_root*, when the caller has it.
    """
    if state is None:
        state = load_model_state(model_root)
    check_config_names(experiment, state)
    return project(state, analyze_resource_budgets(str(model_root)), experiment)


# -- the formulation ---------------------------------------------------------


@dataclass(frozen=True)
class LinkSets:
    """The costed links in two disjoint sets, decided by the domains alone, with the components' domains."""

    #: Component -> its partitions (its current one first), for every component whose domain holds more than one.
    domains: Mapping[str, tuple[str, ...]]
    #: Component -> its constant partition, for every other component whose partition is established.
    fixed: Mapping[str, str]
    constant: tuple[Link, ...]
    variable: tuple[Link, ...]

    def partition_of(self, component: str, assignment: Mapping[str, str]) -> str:
        """*component*'s partition under *assignment* (its current one where the assignment is silent)."""
        if component in self.domains:
            return assignment.get(component, self.domains[component][0])
        return self.fixed[component]

    @property
    def c0(self) -> Fraction:
        """The constant term: the cost of the CONSTANT links that cross, each counted once.

        A CONSTANT link with a free end always crosses (its other end's partition
        is outside the free end's domain, or the two domains are disjoint); a
        fixed / fixed one crosses when its two partitions differ.
        """
        return sum(
            (
                link.cost
                for link in self.constant
                if link.sender in self.domains
                or link.receiver in self.domains
                or self.fixed[link.sender] != self.fixed[link.receiver]
            ),
            Fraction(0),
        )

    def variable_sum(self, assignment: Mapping[str, str]) -> Fraction:
        """``sum cost x cross`` over the VARIABLE links for *assignment*, exact."""
        return sum(
            (
                link.cost
                for link in self.variable
                if self.partition_of(link.sender, assignment) != self.partition_of(link.receiver, assignment)
            ),
            Fraction(0),
        )

    def objective(self, assignment: Mapping[str, str]) -> Fraction:
        """``C0 + variable_sum``: every objective the report states."""
        return self.c0 + self.variable_sum(assignment)


def link_sets(projection: Projection) -> LinkSets:
    """Put every costed link in exactly one of the CONSTANT and VARIABLE sets.

    A component is a variable of the search when it is free and its domain
    holds more than its current partition; every other component whose
    partition is established is fixed there. A link is CONSTANT when its
    crossing takes the same value under every assignment the domains allow --
    fixed / fixed; free / fixed with the fixed partition outside the free end's
    domain (it always crosses); free / free with disjoint domains (it always
    crosses) -- and VARIABLE otherwise. The solver sees the VARIABLE links only.
    """
    domains: dict[str, tuple[str, ...]] = {}
    fixed: dict[str, str] = {}
    for row in projection.table:
        placement = row.placement
        if placement.partition is None:
            continue
        if len(row.domain) > 1:
            domains[placement.component] = row.domain
        else:
            fixed[placement.component] = placement.partition
    constant: list[Link] = []
    variable: list[Link] = []
    for link in projection.links:
        if not link.costed:
            continue
        sender, receiver = link.sender, link.receiver
        if sender not in domains and receiver not in domains:
            constant.append(link)
        elif sender in domains and receiver in domains:
            (variable if set(domains[sender]) & set(domains[receiver]) else constant).append(link)
        else:
            free, other = (sender, receiver) if sender in domains else (receiver, sender)
            (variable if fixed[other] in domains[free] else constant).append(link)
    return LinkSets(domains=domains, fixed=fixed, constant=tuple(constant), variable=tuple(variable))


def loads_of(analysis: ResourceAnalysis) -> tuple[CoreLoad, ...]:
    return tuple(
        CoreLoad(usage.name, usage.resource.enforcement, usage.consumption, usage.limit)
        for usage in sorted(analysis.resources, key=lambda u: u.name)
        if is_core(usage.resource)
    )


def crossing_links(projection: Projection, sets: LinkSets, assignment: Mapping[str, str]) -> set[int]:
    """The indices of the costed links whose ends run in different partitions under *assignment*."""
    return {
        index
        for index, link in enumerate(projection.links)
        if link.costed and sets.partition_of(link.sender, assignment) != sets.partition_of(link.receiver, assignment)
    }


def crossing_calls(projection: Projection, sets: LinkSets, assignment: Mapping[str, str]) -> int:
    return sum(
        1
        for call in projection.calls
        if call.counted and sets.partition_of(call.client, assignment) != sets.partition_of(call.server, assignment)
    )
