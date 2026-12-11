"""The allocation experiment's search: the MILP model, the solver run and the move-set checker.

:func:`solve_curve` is the entry; ``scipy`` is imported inside it only.
"""

from __future__ import annotations

import functools
import math
import shutil
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from swcraft_tools.allocation.config import (
    AllocationConfig,
    NotRepresentableError,
    SolverExecutionError,
    SolverMissingError,
    SolverUnloadableError,
)
from swcraft_tools.allocation.projection import (
    ENFORCEMENT_STRICT,
    CoreLoad,
    Link,
    LinkSets,
    Projection,
    crossing_calls,
    crossing_links,
    loads_of,
)
from swcraft_tools.execution_budget import (
    MAX_FACTOR_DIGITS,
    SECONDS_PER_UNIT,
    finest,
    format_exact,
    parse_budget,
)
from swcraft_tools.model_registry import current_registry
from swcraft_tools.model_state import stored_element_files
from swcraft_tools.resource_analysis import analyze_resource_budgets, exact
from swcraft_tools.validator import check_cross_layer_consistency
from swcraft_tools.yaml_load import load_yaml_document

if TYPE_CHECKING:
    from swcraft_tools.arxml_version import ArxmlVersion

# ---------------------------------------------------------------------------
# The search
# ---------------------------------------------------------------------------

#: The four curve statuses -- the only ones a point carries.
STATUS_OPTIMAL = "optimal"
STATUS_FEASIBLE = "feasible"
STATUS_UNKNOWN = "unknown"
STATUS_INFEASIBLE = "infeasible"
CURVE_STATUSES: tuple[str, ...] = (STATUS_OPTIMAL, STATUS_FEASIBLE, STATUS_UNKNOWN, STATUS_INFEASIBLE)

#: How a candidate enumeration ended -- never a curve status.
ENUMERATION_AT_K = "at K"
ENUMERATION_EXHAUSTED = "exhausted: no further assignment within the tolerance"
ENUMERATION_CUT_SHORT = "cut short by the time limit"

#: Why a checked move set was dropped.
ZERO_RULE_REASON = "the source budget is kept (zero rule)"
TABLE_MISSED_REASON = "a rule the freedom table did not foresee"
#: An implied task budget whose exact finest-unit text the model could not load: the candidate is
#: refused and listed, never the experiment, and the budget is never rounded to fit.
BUDGET_CAP_REASON = f"an implied task budget exceeds {MAX_FACTOR_DIGITS} digits of its finest unit"

NOT_REPRESENTABLE = "the experiment is not representable in the solver's integers"

#: Every coefficient, right-hand side and absolute activity sum stays at or below this: the
#: bound up to which every integer is exactly a binary64 float, the number HiGHS computes in,
#: so no integer the model states is rounded on its way to the solver.
INTEGER_BOUND = 2**53

#: How far a solver value may lie from 0 or 1 and still be read as that integer (HiGHS's
#: default MIP feasibility tolerance). A value farther away is an execution failure, never rounded.
INTEGRALITY_TOLERANCE = 1e-6

#: The solver's one fixed setting besides its log (off) and the per-solve ``time_limit``: a
#: proved optimum at zero relative gap. ``milp`` forwards no thread count and no seed, so
#: HiGHS's own defaults apply to both.
SOLVER_MIP_REL_GAP = 0.0

#: What ``milp``'s status-2 message starts with when HiGHS proved the model infeasible. The
#: same status also carries HiGHS's *model error*, which is an execution failure, never a status.
INFEASIBLE_MESSAGE = "The problem is infeasible."

#: The requirement the missing-solver refusal names.
SOLVER_DISTRIBUTION = "scipy>=1.17.1"


#: The clock every deadline reads; a test replaces it rather than waiting.
_monotonic = time.monotonic


@dataclass(frozen=True)
class Move:
    """One component moved to another partition, each runnable it carries into a task of its period there."""

    component: str
    source: str
    target: str
    #: ``(runnable, source task, target task)`` for each runnable it carries (periodic only).
    runnables: tuple[tuple[str, str, str], ...]


@dataclass(frozen=True)
class TaskEdit:
    """The ``wcet`` edit a move set takes on one touched task, aggregated over every move of the set.

    ``original - outgoing + incoming`` is the new budget, computed exactly in
    seconds. When it is exactly zero the budget is **kept** (the zero rule:
    ``wcet: 0us`` is refused at load and an omitted one is a missing budget on
    a ``strict`` core), and the statement is the budget the moves free. Every
    figure is written in :attr:`unit`, the finest among the task's own unit and
    the unit of every runnable budget moving into or out of it, which holds the
    sum exactly because each term is a whole number of its own, coarser or
    equal, unit. ``original`` stays the
    task's text as written, and so does :attr:`written` whenever the value does
    not change.
    """

    task: str
    partition: str
    #: The task's ``wcet`` as written.
    original: str
    #: The moved budgets, exact seconds.
    outgoing: Fraction
    incoming: Fraction
    #: The finest unit among the task's and the moved runnables' budgets.
    unit: str

    @functools.cached_property
    def original_seconds(self) -> Fraction:
        """:attr:`original` parsed once, exact seconds."""
        return parse_budget(self.original).seconds

    @functools.cached_property
    def computed(self) -> Fraction:
        """The new budget, exact seconds."""
        return self.original_seconds - self.outgoing + self.incoming

    @property
    def kept_by_zero_rule(self) -> bool:
        """The moves would leave the task no budget at all, so it keeps its original one."""
        return self.computed == 0

    @property
    def unchanged(self) -> bool:
        """The moves in and out cancel."""
        return self.computed == self.original_seconds

    @property
    def written(self) -> str:
        """The ``wcet`` the applied copy carries: the original text unless the value changes."""
        if self.unchanged or self.kept_by_zero_rule:
            return self.original
        return format_exact(self.computed, self.unit)

    @property
    def outgoing_text(self) -> str:
        """The budget the moves take out of the task, exact, in :attr:`unit`."""
        return format_exact(self.outgoing, self.unit)

    @property
    def incoming_text(self) -> str:
        """The budget the moves bring into the task, exact, in :attr:`unit`."""
        return format_exact(self.incoming, self.unit)

    @property
    def frees(self) -> str:
        """The budget a zero-rule task keeps with no declared runnable budget left in it, in :attr:`unit`."""
        return format_exact(self.original_seconds if self.kept_by_zero_rule else Fraction(0), self.unit)

    @property
    def over_cap(self) -> bool:
        """Whether :attr:`written` has more than :data:`MAX_FACTOR_DIGITS` digits, which the copy would refuse.

        Decided on the integer count of :attr:`unit`, never on the formatted text; an unchanged or
        zero-rule edit writes the original, which the model loaded, so it is never over the cap.
        """
        if self.unchanged or self.kept_by_zero_rule:
            return False
        return abs(self.computed / SECONDS_PER_UNIT[self.unit]) >= 10**MAX_FACTOR_DIGITS


class BudgetCapExceeded(Exception):
    """A move set whose implied budgets include one the model could not load (over the factor cap)."""

    def __init__(self, edits: tuple[TaskEdit, ...]) -> None:
        super().__init__("an implied task budget exceeds the factor cap")
        #: The edits over the cap, and only those.
        self.edits = edits


@dataclass(frozen=True)
class RefusedSet:
    """A move set the per-candidate ``check-model`` run refused: dropped, cut by a no-good and listed."""

    moves: tuple[Move, ...]
    #: The rule ids the copy was refused under, ``rule:``-prefixed, sorted.
    rules: tuple[str, ...]
    #: :data:`ZERO_RULE_REASON` when every error finding is a threshold breach the zero rule caused,
    #: :data:`TABLE_MISSED_REASON` otherwise -- or :data:`BUDGET_CAP_REASON` when an implied task
    #: budget is over the factor cap: no copy is written, so no ``check-model`` runs, :attr:`rules`
    #: is empty and :attr:`messages` names each task over the cap.
    reason: str
    messages: tuple[str, ...]


@dataclass(frozen=True)
class Solution:
    """A move set that passed ``check-model`` on its scratch copy, with every figure the report states."""

    moves: tuple[Move, ...]
    #: Every search component's partition, the unmoved ones included.
    assignment: Mapping[str, str]
    #: ``C0 + variable_sum`` in bytes x Hz, exact -- never the solver's scaled integer.
    objective: Fraction
    edits: tuple[TaskEdit, ...]
    #: ``analyze_resource_budgets`` of the scratch copy (the project's own for the empty move set),
    #: never the solver's internal figures.
    loads: tuple[CoreLoad, ...]
    #: The cores a move leaves or enters, by name.
    touched_cores: tuple[str, ...]
    #: ``advisory`` cores over their threshold on the copy: reported, never constrained.
    advisory_breaches: tuple[str, ...]
    #: Costed links that become inter-partition, and those that cease to be.
    links_split: tuple[Link, ...]
    links_joined: tuple[Link, ...]
    #: Counted calls whose two ends run in different partitions after the moves.
    calls: int


@dataclass(frozen=True)
class CurvePoint:
    """One point of the curve: the best checked move set of at most ``n`` moves, and how sure the search is."""

    n: int
    status: str
    #: The checked move set; ``None`` at an ``unknown`` or ``infeasible`` point.
    solution: Solution | None
    #: A time limit cut the search short: the status and the move set may differ on another run.
    cut_short: bool
    refused: tuple[RefusedSet, ...]
    #: Timing -- the one kind of field two runs of a completed search may differ in.
    seconds: float


@dataclass(frozen=True)
class Candidate:
    solution: Solution
    #: Within ``tolerance`` of the proved optimum; ``False`` at a ``feasible`` point, where no optimum is proved.
    within_tolerance: bool


@dataclass(frozen=True)
class Curve:
    """The search's answer: the curve over ``N = 1 ... last_solved`` and the candidates at ``candidates_at``.

    ``points`` ends at ``last_solved = min(max_moves, max(1, |F|))``: a point above
    it would be the last one again, so none is built (:func:`solve_curve`).
    """

    #: ``C0``: the cost of the costed links whose crossing no assignment the domains allow changes, that cross.
    constant: Fraction
    #: ``N = 0``, the current state's objective (``C0`` included), computed directly.
    current: Fraction
    points: tuple[CurvePoint, ...]
    #: The ``max_moves`` the experiment asked for; ``points`` stops at :attr:`last_solved`, which may be below it.
    max_moves: int
    #: The curve point the candidates were enumerated at: the requested ``candidates_at``, or
    #: :attr:`last_solved` when that is lower -- always a point of ``points``.
    candidates_at: int
    candidates: tuple[Candidate, ...]
    #: How the enumeration ended; ``None`` where none ran (a point that is not ``optimal``, or whose volume is
    #: not below the current one, so that it moves nothing).
    enumeration: str | None
    #: The tolerance bound's scaled right-hand side, when one was added: ``floor(s x (V* x (1 + tolerance) - C0))``
    #: capped at ``s x (current - C0) - 1``, strictly below the current volume.
    tolerance_bound: int | None
    #: The move sets the enumeration dropped.
    refused: tuple[RefusedSet, ...]
    solver_version: str
    #: Timing.
    seconds: float

    @property
    def last_solved(self) -> int:
        """The last ``N`` solved; every ``N`` above it up to ``max_moves`` has the same answer."""
        return len(self.points)

    def point(self, n: int) -> CurvePoint:
        """The point at *n*, which is at most :attr:`last_solved`."""
        if not 1 <= n <= self.last_solved:
            raise IndexError(f"N = {n} is not a solved point of this curve (1 ... {self.last_solved})")
        return self.points[n - 1]


def _scaled(values: Sequence[Fraction]) -> tuple[list[int], Fraction]:
    """*values* as integers -- times the lcm of their denominators, over the gcd of the result -- and that factor."""
    if not values:
        return [], Fraction(1)
    multiple = math.lcm(*(value.denominator for value in values))
    integers = [int(value * multiple) for value in values]
    divisor = math.gcd(*integers) or 1
    return [integer // divisor for integer in integers], Fraction(multiple, divisor)


def _check_range(integers: Sequence[int], what: str) -> None:
    """Refuse *what* when a coefficient, its right-hand side or its absolute activity sum exceeds the bound.

    The bound is :data:`INTEGER_BOUND`, ``2**53``: every integer up to it is exactly a binary64 float.
    """
    if any(abs(integer) > INTEGER_BOUND for integer in integers) or sum(abs(i) for i in integers) > INTEGER_BOUND:
        raise NotRepresentableError(
            f"{NOT_REPRESENTABLE}: the {what} needs a coefficient, a right-hand side or an activity bound "
            "beyond 2**53 once its exact rationals are scaled to integers"
        )


@dataclass(frozen=True)
class _Row:
    """One linear constraint ``at_least <= sum coefficient x variable <= at_most`` in integers; ``None``: unbounded."""

    terms: tuple[tuple[int, int], ...]
    at_least: int | None
    at_most: int | None

    def holds(self, values: Sequence[int]) -> bool:
        activity = sum(coefficient * values[index] for index, coefficient in self.terms)
        return (self.at_least is None or activity >= self.at_least) and (
            self.at_most is None or activity <= self.at_most
        )


class SearchModel:
    """The 0/1 linear model of one curve point, built from inputs sorted by name, an exact no-good per *no_goods* entry.

    The model is held in exact integers and handed to ``scipy.optimize.milp`` (HiGHS) by
    :meth:`solve`. *solver* is the ``scipy`` module, with ``scipy.optimize`` and
    ``scipy.sparse`` imported.

    **The objective is lexicographic, in one solve.** It minimises
    ``s x variable_sum x (|F| + 1) + sum moved``, where ``sum moved`` counts the
    search components away from their current partition: the volume first and,
    among assignments of equal volume, the one that moves fewest. ``sum moved``
    never exceeds ``|F|``, so no number of moves outweighs one step of the
    scaled volume, and a move that changes no volume is never part of a point's
    answer. The tie-break does not change what a point answers, the best volume
    with at most ``n`` moves.

    Raises:
        NotRepresentableError: a constraint or the objective does not fit the solver's integers.
    """

    def __init__(
        self, solver: Any, projection: Projection, sets: LinkSets, n: int, no_goods: Sequence[Mapping[str, str]] = ()
    ) -> None:
        self.solver = solver
        self.n = n
        self.sets = sets
        #: The variables' names by index, ``x[component,partition]`` and ``same[link,partition]``.
        self.names: list[str] = []
        self.rows: list[_Row] = []
        self.components: tuple[str, ...] = tuple(sorted(sets.domains))
        self.current: dict[str, str] = {name: sets.domains[name][0] for name in self.components}
        self.x: dict[tuple[str, str], int] = {}
        for name in self.components:
            for partition in sorted(sets.domains[name]):
                self.x[(name, partition)] = self._variable(f"x[{name},{partition}]")
            self._add({self.x[(name, p)]: 1 for p in sorted(sets.domains[name])}, 1, 1, "placement")
        #: The crossing of each VARIABLE link, in ``sets.variable``'s order, as ``1 + sum(sign x variable)``.
        self.cross: list[list[tuple[int, int]]] = [
            self._crossing(index, link) for index, link in enumerate(sets.variable)
        ]
        self._objective()
        self._core_constraints(projection)
        if self.components:
            # sum moved <= n, i.e. sum x[c, current(c)] >= |F| - n.
            self._add(
                {self.x[(name, self.current[name])]: 1 for name in self.components},
                len(self.components) - n,
                None,
                "move budget",
            )
        for assignment in no_goods:
            self.add_no_good(assignment)

    def _variable(self, name: str) -> int:
        self.names.append(name)
        return len(self.names) - 1

    def _add(self, terms: Mapping[int, int], at_least: int | None, at_most: int | None, what: str) -> None:
        bounds = [bound for bound in (at_least, at_most) if bound is not None]
        _check_range([*terms.values(), *bounds], what)
        self.rows.append(_Row(tuple(sorted(terms.items())), at_least, at_most))

    def _crossing(self, index: int, link: Link) -> list[tuple[int, int]]:
        domains, fixed = self.sets.domains, self.sets.fixed
        sender, receiver = link.sender, link.receiver
        if sender in domains and receiver in domains:
            # free / free: same[l, p] <=> x[c, p] and x[d, p], so cross = 1 - sum_p same[l, p].
            terms: list[tuple[int, int]] = []
            for partition in sorted(set(domains[sender]) & set(domains[receiver])):
                same = self._variable(f"same[{index},{partition}]")
                left, right = self.x[(sender, partition)], self.x[(receiver, partition)]
                self._add({same: 1, left: -1}, None, 0, "crossing")  # same <= left
                self._add({same: 1, right: -1}, None, 0, "crossing")  # same <= right
                self._add({same: 1, left: -1, right: -1}, -1, None, "crossing")  # same >= left + right - 1
                terms.append((same, -1))
            return terms
        # free / fixed: cross = 1 - x[c, q].
        free, other = (sender, receiver) if sender in domains else (receiver, sender)
        return [(self.x[(free, fixed[other])], -1)]

    def cross_value(self, index: int, values: Sequence[int]) -> int:
        """The VARIABLE link *index*'s crossing under the 0/1 *values* (1 when the ends' partitions differ)."""
        return 1 + sum(values[variable] * sign for variable, sign in self.cross[index])

    def _objective(self) -> None:
        constant = Fraction(0)
        coefficients: dict[int, Fraction] = {}
        for terms, link in zip(self.cross, self.sets.variable, strict=True):
            constant += link.cost
            for variable, sign in terms:
                coefficients[variable] = coefficients.get(variable, Fraction(0)) + link.cost * sign
        keys = list(coefficients)
        integers, scale = _scaled([*(coefficients[key] for key in keys), constant])
        weight = len(self.components) + 1
        # The volume's integers times |F| + 1, then sum moved: |F| unit coefficients and the constant |F|.
        _check_range(
            [*(integer * weight for integer in integers), *[1] * len(self.components), len(self.components)],
            "objective",
        )
        #: The objective's scale ``s``: ``s x variable_sum`` has integer coefficients, an integer for every assignment.
        self.objective_scale = scale
        #: The volume part's terms, ``(variable, integer)``: what ``s x variable_sum`` sums besides its constant.
        self.objective_terms: list[tuple[int, int]] = [
            (key, integer) for key, integer in zip(keys, integers[:-1], strict=True) if integer != 0
        ]
        #: ``s x variable_sum``'s constant term; the tolerance bound moves it right.
        self.volume_constant = integers[-1]
        #: The objective the solver minimises, by variable index, its constant dropped:
        #: ``(|F| + 1) x s x variable_sum - sum_c x[c, current(c)]``.
        self.objective: dict[int, int] = {}
        for variable, integer in self.objective_terms:
            self.objective[variable] = self.objective.get(variable, 0) + integer * weight
        for name in self.components:
            key = self.x[(name, self.current[name])]
            self.objective[key] = self.objective.get(key, 0) - 1

    def _core_constraints(self, projection: Projection) -> None:
        shares = {row.placement.component: row.placement.share for row in projection.table}
        #: The ``strict`` cores a constraint was built for, by name.
        self.constrained_cores: list[str] = []
        for load in sorted(projection.loads, key=lambda each: each.core):
            if load.enforcement != ENFORCEMENT_STRICT:
                continue  # an advisory core's breach is reported per point and per candidate, never constrained
            on_core = [
                (name, partition)
                for name in self.components
                for partition in sorted(self.sets.domains[name])
                if projection.partitions.get(partition) == load.core
            ]
            if not on_core:
                continue
            base = load.load - sum(
                (
                    shares[name]
                    for name in self.components
                    if projection.partitions.get(self.current[name]) == load.core
                ),
                Fraction(0),
            )
            integers, _scale = _scaled([*(shares[name] for name, _partition in on_core), load.threshold - base])
            _check_range(integers, f"constraint of core '{load.core}'")
            terms: dict[int, int] = {}
            for key, integer in zip(on_core, integers[:-1], strict=True):
                terms[self.x[key]] = terms.get(self.x[key], 0) + integer
            self._add(terms, None, integers[-1], f"constraint of core '{load.core}'")
            self.constrained_cores.append(load.core)

    def add_no_good(self, assignment: Mapping[str, str]) -> None:
        """Exclude exactly *assignment*: ``sum_c x[c, a(c)] <= |F| - 1`` over every search component."""
        if self.components:
            self._add(
                {self.x[(name, assignment[name])]: 1 for name in self.components},
                None,
                len(self.components) - 1,
                "no-good",
            )

    def add_superset_no_good(self, assignment: Mapping[str, str]) -> None:
        """Exclude *assignment*'s move set and every superset: ``sum_{c moved} x[c, a(c)] <= |moved| - 1``.

        Added only for an accepted candidate (a refused set keeps the exact
        no-good: a superset of a refused set may pass the check). The argument is
        :func:`_enumerate`'s.
        """
        moved = [name for name in self.components if assignment[name] != self.current[name]]
        if moved:
            self._add({self.x[(name, assignment[name])]: 1 for name in moved}, None, len(moved) - 1, "no-good")

    def add_tolerance_bound(self, optimum: Fraction, tolerance: Fraction, current: Fraction) -> int:
        """``s x variable_sum <= min(floor(s x (V* x (1 + tolerance) - C0)), s x (current - C0) - 1)``.

        On the volume part alone: ``C0`` is moved right before scaling, and the
        move count, the objective's tie-break, takes no part in the bound. The
        second term caps the bound strictly below the *current* volume, whatever
        the tolerance: a move set that does not improve on the current state is
        no answer, so it is never a candidate. ``s x (current - C0)`` is the
        volume expression at the current assignment, an integer.
        """
        bound = min(
            math.floor(self.objective_scale * (optimum * (1 + tolerance) - self.sets.c0)),
            math.ceil(self.objective_scale * (current - self.sets.c0)) - 1,
        )
        _check_range([bound], "tolerance bound")
        if self.objective_terms:
            self._add(dict(self.objective_terms), None, bound - self.volume_constant, "tolerance bound")
        return bound

    def solve(self, time_limit: float) -> Any:
        """One ``scipy.optimize.milp`` run of the model within *time_limit* seconds: its ``OptimizeResult``, unread."""
        optimize, sparse = self.solver.optimize, self.solver.sparse
        width = len(self.names)
        objective = [0] * width
        for variable, coefficient in self.objective.items():
            objective[variable] = coefficient
        rows: list[int] = []
        columns: list[int] = []
        data: list[float] = []
        floors: list[float] = []
        ceilings: list[float] = []
        for number, row in enumerate(self.rows):
            for variable, coefficient in row.terms:
                rows.append(number)
                columns.append(variable)
                data.append(float(coefficient))
            floors.append(-math.inf if row.at_least is None else float(row.at_least))
            ceilings.append(math.inf if row.at_most is None else float(row.at_most))
        matrix = sparse.csr_array((data, (rows, columns)), shape=(len(self.rows), width))
        return optimize.milp(
            [float(coefficient) for coefficient in objective],
            integrality=[1] * width,
            bounds=optimize.Bounds(0, 1),
            constraints=optimize.LinearConstraint(matrix, floors, ceilings),
            options={"mip_rel_gap": SOLVER_MIP_REL_GAP, "disp": False, "time_limit": time_limit},
        )

    def exact_values(self, x: Any) -> list[int] | None:
        """*x* as exact 0/1 integers, or ``None`` when it is no such assignment of this model.

        Every value must be finite and within :data:`INTEGRALITY_TOLERANCE` of 0 or 1; the
        rounded values must then satisfy every row exactly, in integers -- the solver's own
        feasibility is toleranced, this check is not.
        """
        if x is None or len(x) != len(self.names):
            return None
        values: list[int] = []
        for value in (float(each) for each in x):
            if not math.isfinite(value):
                return None
            rounded = round(value)
            if rounded not in (0, 1) or abs(value - rounded) > INTEGRALITY_TOLERANCE:
                return None
            values.append(rounded)
        return values if all(row.holds(values) for row in self.rows) else None


def _run_solver(search: SearchModel, max_time_in_seconds: float) -> tuple[str, dict[str, str] | None]:
    """One solve of *search* within *max_time_in_seconds*: the status's name and, with a solution, its assignment.

    The names are ``OPTIMAL``, ``FEASIBLE`` (the limit cut the solve after a solution),
    ``UNKNOWN`` (before one) and ``INFEASIBLE``; any other name describes an execution
    failure, which the caller raises. ``milp``'s status 0 is ``OPTIMAL``, 1 (a time or
    iteration limit) ``FEASIBLE`` with a solution and ``UNKNOWN`` without, 2 ``INFEASIBLE``
    only when its message says HiGHS proved it; every solution is read through
    :meth:`SearchModel.exact_values` first, and one it refuses is a failure.
    """
    if not search.names:
        return "OPTIMAL", {}  # nothing to decide: the empty assignment is the one answer
    result = search.solve(max_time_in_seconds)
    status = int(result.status)
    if status == 2:
        if str(result.message).startswith(INFEASIBLE_MESSAGE):
            return "INFEASIBLE", None
        return f"status 2 without a proof of infeasibility ({result.message})", None
    if status not in (0, 1):
        return f"status {status} ({result.message})", None
    if result.x is None:
        return ("UNKNOWN", None) if status == 1 else ("status 0 without a solution", None)
    values = search.exact_values(result.x)
    if values is None:
        return "a solution that is not an exact 0/1 assignment satisfying every constraint", None
    assignment = {key[0]: key[1] for key, variable in search.x.items() if values[variable] == 1}
    return ("OPTIMAL" if status == 0 else "FEASIBLE"), assignment


# -- the per-candidate check -------------------------------------------------


def moves_of(projection: Projection, sets: LinkSets, assignment: Mapping[str, str]) -> tuple[Move, ...]:
    """The moves *assignment* makes, by component name, each periodic runnable a move carries into its target task."""
    moves: list[Move] = []
    for name in sorted(sets.domains):
        source = sets.domains[name][0]
        target = assignment.get(name, source)
        if target == source:
            continue
        row = projection.row(name)
        tasks = row.target(target).target_tasks
        runnables = tuple((each.runnable, each.task, tasks[each.runnable]) for each in row.placement.runnables)
        moves.append(Move(component=name, source=source, target=target, runnables=runnables))
    return tuple(moves)


def write_move_set(
    model_root: str | Path, copy_root: Path, projection: Projection, moves: Sequence[Move]
) -> tuple[TaskEdit, ...]:
    """Copy the model under *model_root* to *copy_root* and apply *moves* there: the model the architect would get.

    The moved entries leave the source task's ``runnables`` and join the target
    task's in the form the source entry used; the implied ``wcet`` edits are
    aggregated per touched task (``original - outgoing + incoming``, exact, in
    the finest unit involved; a final zero kept unchanged). Each touched task
    file is parsed and dumped with the writers' settings -- never through
    ``writer`` -- and every other file of the copy is byte-identical to its
    source.

    Every edit is computed before anything is written: when an implied budget's
    text has more than :data:`MAX_FACTOR_DIGITS` digits -- which the copy would
    refuse at load -- nothing is copied or written and :class:`BudgetCapExceeded`
    carries the edits over the cap, so the caller refuses the candidate rather than the run.
    """
    identities = projection.identities
    files = stored_element_files(Path(model_root), "tasks", registry=current_registry())
    documents: dict[str, dict[str, Any]] = {}

    def document(task: str) -> dict[str, Any]:
        if task not in documents:
            parsed = load_yaml_document(files[task][0].path.read_text(encoding="utf-8"))
            # The copy is of a model the reader loaded and check-model passed: every task file is a mapping.
            assert isinstance(parsed, dict)
            documents[task] = parsed
        return documents[task]

    costs = {
        (row.placement.component, each.runnable): each.budget
        for row in projection.table
        for each in row.placement.runnables
    }
    outgoing: dict[str, Fraction] = {}
    incoming: dict[str, Fraction] = {}
    units: dict[str, set[str]] = {}
    for move in moves:
        for runnable_name, source_task, target_task in move.runnables:
            source_document, target_document = document(source_task), document(target_task)
            kept: list[Any] = []
            moved: list[Any] = []
            for entry in source_document.get("runnables") or []:
                matches = (
                    isinstance(entry, dict)
                    and entry.get("runnable") == runnable_name
                    and identities.type_of(entry.get("swc"), entry.get("instance")) == move.component
                )
                (moved if matches else kept).append(entry)
            source_document["runnables"] = kept
            target_document["runnables"] = [*(target_document.get("runnables") or []), *moved]
            cost = costs[(move.component, runnable_name)]
            seconds = Fraction(0) if cost is None else cost.seconds
            outgoing[source_task] = outgoing.get(source_task, Fraction(0)) + seconds
            incoming[target_task] = incoming.get(target_task, Fraction(0)) + seconds
            if cost is not None:
                units.setdefault(source_task, set()).add(cost.unit)
                units.setdefault(target_task, set()).add(cost.unit)
    edits: list[TaskEdit] = []
    for task in sorted(documents):
        task_document = documents[task]
        original = str(task_document["wcet"])
        edits.append(
            TaskEdit(
                task=task,
                partition=str(task_document["partition"]),
                original=original,
                outgoing=outgoing.get(task, Fraction(0)),
                incoming=incoming.get(task, Fraction(0)),
                unit=finest({parse_budget(original).unit, *units.get(task, set())}),
            )
        )
    over_cap = tuple(edit for edit in edits if edit.over_cap)
    if over_cap:
        raise BudgetCapExceeded(over_cap)
    shutil.copytree(model_root, copy_root)
    copied = stored_element_files(copy_root, "tasks", registry=current_registry())
    for edit in edits:
        task_document = documents[edit.task]
        task_document["wcet"] = edit.written
        copied[edit.task][0].path.write_text(
            yaml.safe_dump(task_document, default_flow_style=False, sort_keys=False), encoding="utf-8", newline="\n"
        )
    return tuple(edits)


class _Checker:
    """Applies a move set to a scratch copy outside the project, runs the gate, and remembers each answer."""

    def __init__(
        self, model_root: str | Path, projection: Projection, arxml_version: ArxmlVersion | None = None
    ) -> None:
        self.model_root = model_root
        self.arxml_version = arxml_version
        self.projection = projection
        self.sets = projection.sets
        self.answers: dict[tuple[tuple[str, str], ...], Solution | RefusedSet] = {}
        self.current_crossing = crossing_links(projection, self.sets, {})

    def __call__(self, assignment: Mapping[str, str]) -> Solution | RefusedSet:
        key = tuple(sorted(assignment.items()))
        if key not in self.answers:
            self.answers[key] = self._check(assignment)
        return self.answers[key]

    def _check(self, assignment: Mapping[str, str]) -> Solution | RefusedSet:
        moves = moves_of(self.projection, self.sets, assignment)
        if not moves:
            # The model itself, which check-model passed before any solve.
            return self._solution(assignment, moves, (), self.projection.loads)
        scratch = Path(tempfile.mkdtemp(prefix="swcraft-allocation-"))
        try:
            copy_root = scratch / "model"
            try:
                edits = write_move_set(self.model_root, copy_root, self.projection, moves)
            except BudgetCapExceeded as exceeded:
                return RefusedSet(
                    moves=moves,
                    rules=(),
                    reason=BUDGET_CAP_REASON,
                    messages=tuple(
                        f"task '{edit.task}' would need wcet {edit.written}, more than {MAX_FACTOR_DIGITS} digits"
                        for edit in exceeded.edits
                    ),
                )
            result = check_cross_layer_consistency(str(copy_root), self.arxml_version)
            loads = loads_of(analyze_resource_budgets(str(copy_root)))
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        if result.consistent:
            return self._solution(assignment, moves, edits, loads)
        zero_rule_cores = {self.projection.partitions.get(edit.partition) for edit in edits if edit.kept_by_zero_rule}
        zero_rule = all(
            record.rule == "hardware.threshold-breach"
            and any(subject.layer == "hardware" and subject.element in zero_rule_cores for subject in record.subjects)
            for record in result.records
        )
        return RefusedSet(
            moves=moves,
            rules=tuple(sorted({f"rule:{record.rule}" for record in result.records})),
            reason=ZERO_RULE_REASON if zero_rule else TABLE_MISSED_REASON,
            messages=tuple(record.message for record in result.records),
        )

    def _solution(
        self,
        assignment: Mapping[str, str],
        moves: tuple[Move, ...],
        edits: tuple[TaskEdit, ...],
        loads: tuple[CoreLoad, ...],
    ) -> Solution:
        partitions = self.projection.partitions
        touched = {core for move in moves for core in (partitions.get(move.source), partitions.get(move.target))}
        full = {name: self.sets.partition_of(name, assignment) for name in sorted(self.sets.domains)}
        crossing = crossing_links(self.projection, self.sets, full)
        links = self.projection.links
        return Solution(
            moves=moves,
            assignment=full,
            objective=self.sets.objective(full),
            edits=edits,
            loads=loads,
            touched_cores=tuple(sorted(core for core in touched if core is not None)),
            advisory_breaches=tuple(load.core for load in loads if load.advisory_breached),
            links_split=tuple(links[index] for index in sorted(crossing - self.current_crossing)),
            links_joined=tuple(links[index] for index in sorted(self.current_crossing - crossing)),
            calls=crossing_calls(self.projection, self.sets, full),
        )


# -- the curve ---------------------------------------------------------------


def move_set_key(moves: Sequence[Move]) -> tuple[tuple[str, str, str], ...]:
    """A move set's names, ``(component, source, target)`` by component: its identity in the report and in the order."""
    return tuple((move.component, move.source, move.target) for move in moves)


def candidate_order(solution: Solution) -> tuple[Fraction, int, tuple[tuple[str, str, str], ...]]:
    """The enumerated candidates' order: by volume, then by the number of moves, then by the move set's names."""
    return solution.objective, len(solution.moves), move_set_key(solution.moves)


#: The answers of :func:`_run_solver` that are statuses; any other is an execution failure.
_SOLVER_ANSWERS = frozenset({"OPTIMAL", "FEASIBLE", "UNKNOWN", "INFEASIBLE"})


@dataclass
class _Context:
    solver: Any
    projection: Projection
    experiment: AllocationConfig
    checker: _Checker
    #: Every assignment the check refused, at any point: a set refused at one N is refused at every N.
    refused: list[dict[str, str]]
    #: ``N = 0``'s volume: a point improves only on a volume strictly below it.
    current: Fraction


@dataclass
class _Enumeration:
    candidates: tuple[Candidate, ...] = ()
    end: str | None = None
    bound: int | None = None
    refused: tuple[RefusedSet, ...] = ()


def _remaining(deadline: float, context: _Context) -> float:
    """The seconds left before *deadline*, never above ``time_limit_s``.

    ``(started + limit) - now`` rounds in floating point: when the clock has not
    advanced since ``started`` -- Windows' ``time.monotonic`` ticks about every
    16 ms -- the difference can exceed the limit by one unit in the last place,
    and the solver would be handed more time than the user allowed.
    """
    return min(deadline - _monotonic(), context.experiment.search.time_limit_s)


def _solve_point(context: _Context, n: int, enumerate_candidates: bool) -> tuple[CurvePoint, _Enumeration]:
    """Curve point *n* under one deadline, shared by its first solve, its re-solves and the enumeration."""
    started = _monotonic()
    deadline = started + context.experiment.search.time_limit_s
    search = SearchModel(context.solver, context.projection, context.projection.sets, n, context.refused)
    refused: list[RefusedSet] = []
    status, solution, cut_short = STATUS_UNKNOWN, None, True
    while (remaining := _remaining(deadline, context)) > 0:
        name, assignment = _run_solver(search, remaining)
        if name not in _SOLVER_ANSWERS:
            raise SolverExecutionError(f"the solver answered {name} at N = {n}: an execution failure")
        if name == "INFEASIBLE":
            status, cut_short = STATUS_INFEASIBLE, False
            break
        if assignment is None:
            break  # the limit cut the solve short before any solution: unknown
        checked = context.checker(assignment)
        if isinstance(checked, Solution):
            status = STATUS_OPTIMAL if name == "OPTIMAL" else STATUS_FEASIBLE
            solution, cut_short = checked, name != "OPTIMAL"
            break
        refused.append(checked)
        context.refused.append(assignment.copy())
        search.add_no_good(assignment)
    if solution is not None and solution.moves and solution.objective >= context.current:
        # A move set that buys no volume is no part of the answer: the point moves nothing. The lexicographic
        # objective already answers so at a proved optimum; a feasible incumbent is held to the same rule.
        empty = context.checker({})
        assert isinstance(empty, Solution)  # the empty move set is the model itself, which check-model passed
        solution = empty
    enumeration = _Enumeration()
    if enumerate_candidates and solution is not None and solution.objective < context.current:
        if status == STATUS_OPTIMAL:
            enumeration = _enumerate(context, search, solution, deadline)
        else:
            # A feasible point: its checked incumbent, without a tolerance claim (no optimum is proved).
            enumeration = _Enumeration(candidates=(Candidate(solution, within_tolerance=False),))
    point = CurvePoint(
        n=n,
        status=status,
        solution=solution,
        cut_short=cut_short,
        refused=tuple(refused),
        seconds=_monotonic() - started,
    )
    return point, enumeration


def _enumerate(context: _Context, search: SearchModel, optimum: Solution, deadline: float) -> _Enumeration:
    """Up to ``candidates`` checked move sets within the tolerance of the proved *optimum*, in the point's time.

    Every candidate's volume is strictly below the current one (the bound's cap).

    **The superset no-good.** After each accepted candidate ``S`` -- the optimum
    first -- the search adds ``sum_{c moved in S} x[c, target_c] <= |S| - 1``, so
    no later candidate contains ``S``'s moves. Candidates come in objective order,
    so such a superset would be volume-neutral padding or dominated by ``S``. A
    ``FEASIBLE`` answer means the deadline cut the solve: its set is checked and
    kept if accepted, without a superset no-good, and the enumeration ends cut
    short, so that list is not the ``K`` best. A set the check *refuses* keeps the
    exact-assignment no-good alone, because a superset of a refused set may pass
    the check. *What it does not reach*: two candidates that overlap without one
    containing the other are both kept.
    """
    bound = search.add_tolerance_bound(optimum.objective, exact(context.experiment.search.tolerance), context.current)
    # The optimum is the first candidate: it, and every superset of its move set, is excluded.
    search.add_superset_no_good(optimum.assignment)
    search.add_no_good(search.current)  # the empty move set is never a candidate (the bound excludes it too)
    kept = [optimum]
    refused: list[RefusedSet] = []
    end = ENUMERATION_AT_K
    while len(kept) < context.experiment.search.candidates:
        remaining = _remaining(deadline, context)
        if remaining <= 0:
            end = ENUMERATION_CUT_SHORT
            break
        name, assignment = _run_solver(search, remaining)
        if name not in _SOLVER_ANSWERS:
            raise SolverExecutionError(
                f"the solver answered {name} enumerating the candidates at N = {search.n}: an execution failure"
            )
        if name == "INFEASIBLE":
            end = ENUMERATION_EXHAUSTED
            break
        if assignment is None:
            end = ENUMERATION_CUT_SHORT
            break
        search.add_no_good(assignment)
        checked = context.checker(assignment)
        if isinstance(checked, Solution):
            kept.append(checked)
        else:
            refused.append(checked)
            context.refused.append(assignment.copy())
        if name == "FEASIBLE":
            # The deadline cut this solve: its set is not proved next in the order, so no superset no-good may
            # follow from it and the enumeration ends here, cut short.
            end = ENUMERATION_CUT_SHORT
            break
        if isinstance(checked, Solution):
            search.add_superset_no_good(assignment)
    # The point's proved optimum first; the enumerated ones by volume, then by their number of moves, then
    # by their move sets' names -- never in the order the solver found them.
    ordered = [optimum, *sorted(kept[1:], key=candidate_order)]
    return _Enumeration(
        candidates=tuple(Candidate(each, within_tolerance=True) for each in ordered),
        end=end,
        bound=bound,
        refused=tuple(refused),
    )


def solve_curve(
    model_root: str | Path,
    projection: Projection,
    experiment: AllocationConfig,
    arxml_version: ArxmlVersion | None = None,
) -> Curve:
    """The curve over ``N = 1 ... min(max_moves, max(1, |F|))`` and its candidates, every move set checked.

    ``scipy`` is imported here alone, so a ``swcraft`` without it runs every other command. Every curve
    point's move set and every candidate is applied to a scratch copy of *model_root* and run through
    ``check_cross_layer_consistency``; one refused on an error finding (a warning cuts nothing) is
    dropped, excluded at every later ``N`` and listed. Nothing is written into the model.

    No point above ``max(1, |F|)`` is built (``|F|`` the search components): ``last_solved`` is the highest
    ``N`` solved, and candidates asked for above it are enumerated at ``last_solved`` (``candidates_at``).

    Two runs give the same curve, up to the timing fields, only when the inputs, the solver's version
    and settings are the same and every search completed before its limit; a point or a candidate list
    a time limit cut short is marked so and may differ. A point is ``optimal`` when HiGHS proves an
    optimum at zero relative gap, re-verified exactly; HiGHS works in floating point with tolerances,
    so a better assignment its bound pruned would be missed undetected.

    Raises:
        SolverMissingError: ``scipy`` cannot be imported.
        SolverUnloadableError: ``scipy`` is installed but its native libraries cannot be loaded.
        NotRepresentableError: a constraint, the objective or the tolerance bound does not fit the solver's integers.
        SolverExecutionError: the solver answered an error status, or a solution that is no exact 0/1 assignment.
    """
    try:
        import scipy.optimize  # noqa: PLC0415 -- optional: scipy, needed by the allocation solver alone
        import scipy.sparse  # noqa: PLC0415 -- optional: scipy, needed by the allocation solver alone
    except ModuleNotFoundError:
        raise SolverMissingError(
            "the allocation search needs the solver 'scipy', which cannot be imported: install the "
            f"swcraft-tools wheel's dependency with pip install '{SOLVER_DISTRIBUTION}'"
        ) from None
    except (ImportError, OSError):
        raise SolverUnloadableError(
            "the allocation search's solver 'scipy' is installed but its native libraries cannot be loaded "
            f"on this machine: reinstall it with pip install --force-reinstall '{SOLVER_DISTRIBUTION}'"
        ) from None
    started = _monotonic()
    sets = projection.sets
    candidates_at = experiment.search.candidates_at
    assert candidates_at is not None  # its field_validator (validate_default) fills it with max_moves when omitted
    last = min(experiment.search.max_moves, max(1, len(sets.domains)))
    enumerate_at = min(candidates_at, last)
    # Built once before any solve, so an experiment the solver's integers cannot represent is refused first.
    SearchModel(scipy, projection, sets, last)
    # Each move set is judged at the project's ARXML version, as `check-model` judges it.
    checker = _Checker(model_root, projection, arxml_version)
    context = _Context(scipy, projection, experiment, checker, [], projection.current_volume)
    points: list[CurvePoint] = []
    enumeration = _Enumeration()
    for n in range(1, last + 1):
        point, answer = _solve_point(context, n, enumerate_candidates=n == enumerate_at)
        points.append(point)
        if n == enumerate_at:
            enumeration = answer
    return Curve(
        constant=sets.c0,
        current=projection.current_volume,
        points=tuple(points),
        max_moves=experiment.search.max_moves,
        candidates_at=enumerate_at,
        candidates=enumeration.candidates,
        enumeration=enumeration.end,
        tolerance_bound=enumeration.bound,
        refused=enumeration.refused,
        solver_version=str(getattr(scipy, "__version__", "unknown")),
        seconds=_monotonic() - started,
    )
