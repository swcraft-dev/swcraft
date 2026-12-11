"""The allocation experiment (CARMA): where a component can move, and what the move buys.

- **The configuration** (``config``): :class:`AllocationConfig`, :func:`load_config` and the
  model-dependent ``check_config_names``.
- **The projections** (``projection``, ``project``): each component type's partition and core, and
  whether it is free to move or why not; the freedom table (every free component against every other
  partition, *admissible* or every reason with its class, the row's class the highest by
  ``CLASS_PRECEDENCE``); the link graph (one link per sender-receiver data element, costed
  ``size x frequency`` in bytes x Hz as an exact ``Fraction``, the uncostable links excluded and listed,
  client-server calls counted, never costed); and the current state (core loads and thresholds,
  inter-partition volume and calls).
- **The search** (``search``, :func:`solve_curve`): ``scipy.optimize.milp`` (HiGHS). Every move set it
  proposes is checked by ``check_cross_layer_consistency`` on a scratch copy of the model before it is
  reported; only an error finding refuses a move.
- **The report** (``report``, :func:`result_document`, :func:`render_markdown`, :func:`run_allocation`):
  ``result.json`` and the ``report.md`` rendered from it, names only, every figure an integer or a
  rational, written under ``<dist_root>/experiments/<name>/``.

Each part is a module importing only the parts before it. Every load and share is a ``Fraction`` from
:mod:`swcraft_tools.resource_analysis`. The package never imports ``writer`` nor ``editing``: an experiment
writes nothing into the model. It does not reach:

- a type placed more than once, or nowhere, which is not free (the unit of a move is a type);
- a per-core cost: a runnable costs the same on every core, and a moved periodic runnable joins an
  existing task of its period in the target partition (no task is created, moved or re-budgeted);
- an initialization or server runnable, never moved nor costed; a free caller of a server may move,
  its call then counted as crossing;
- a physical size: a size is bits over eight, and an application type is sized only through the
  implementation type its sender's mapping sets pair it with.
"""

from __future__ import annotations

from swcraft_tools.allocation.config import (
    DEFAULT_NAME,
    DEFAULT_TIME_LIMIT_S,
    AllocationConfig,
    AllocationConstraints,
    AllocationError,
    AllocationSearch,
    ConfigFileUnreadableError,
    ExperimentError,
    ModelRefusedError,
    NotRepresentableError,
    SolverExecutionError,
    SolverMissingError,
    SolverUnloadableError,
    load_config,
    parse_config,
)
from swcraft_tools.allocation.projection import (
    ADMISSIBLE,
    CLASS_HARD,
    CLASS_LOCKED,
    CLASS_REMOVABLE,
    CLASS_SAFETY,
    FREQUENCY_NOT_ESTABLISHED,
    NOT_FREE_EXTERNAL,
    NOT_FREE_NO_RUNNABLE,
    NOT_FREE_NO_TASKED_RUNNABLE,
    NOT_FREE_PLACED_NOWHERE,
    NOT_FREE_TWO_PARTITIONS,
    NOT_FREE_UNDEFINED_WALK,
    UNSIZED_EXTERNAL_INTERFACE,
    UNSIZED_NO_MAPPING,
    UNSIZED_SHAPE,
    UNSIZED_UNDECLARED,
    Projection,
    link_sets,
    read_projection,
    runnable_kind,
)
from swcraft_tools.allocation.report import (
    NO_TOLERANCE_CLAIM,
    REPORT_SECTIONS,
    RESULT_SCHEMA_VERSION,
    SECTION_DATA_GAPS,
    AllocationRun,
    Fingerprint,
    ReportLinks,
    read_report_links,
    render_markdown,
    result_document,
    result_json,
    run_allocation,
    summary_line,
)
from swcraft_tools.allocation.search import (
    BUDGET_CAP_REASON,
    CURVE_STATUSES,
    ENUMERATION_AT_K,
    ENUMERATION_CUT_SHORT,
    ENUMERATION_EXHAUSTED,
    NOT_REPRESENTABLE,
    STATUS_FEASIBLE,
    STATUS_INFEASIBLE,
    STATUS_OPTIMAL,
    STATUS_UNKNOWN,
    TABLE_MISSED_REASON,
    ZERO_RULE_REASON,
    BudgetCapExceeded,
    Curve,
    CurvePoint,
    Move,
    RefusedSet,
    SearchModel,
    Solution,
    candidate_order,
    move_set_key,
    moves_of,
    solve_curve,
    write_move_set,
)

__all__ = [
    "ADMISSIBLE",
    "AllocationConfig",
    "AllocationConstraints",
    "AllocationError",
    "AllocationRun",
    "AllocationSearch",
    "BUDGET_CAP_REASON",
    "BudgetCapExceeded",
    "CLASS_HARD",
    "CLASS_LOCKED",
    "CLASS_REMOVABLE",
    "CLASS_SAFETY",
    "CURVE_STATUSES",
    "ConfigFileUnreadableError",
    "Curve",
    "CurvePoint",
    "DEFAULT_NAME",
    "DEFAULT_TIME_LIMIT_S",
    "ENUMERATION_AT_K",
    "ENUMERATION_CUT_SHORT",
    "ENUMERATION_EXHAUSTED",
    "ExperimentError",
    "FREQUENCY_NOT_ESTABLISHED",
    "Fingerprint",
    "ModelRefusedError",
    "Move",
    "NOT_FREE_EXTERNAL",
    "NOT_FREE_NO_RUNNABLE",
    "NOT_FREE_NO_TASKED_RUNNABLE",
    "NOT_FREE_PLACED_NOWHERE",
    "NOT_FREE_TWO_PARTITIONS",
    "NOT_FREE_UNDEFINED_WALK",
    "NOT_REPRESENTABLE",
    "NO_TOLERANCE_CLAIM",
    "NotRepresentableError",
    "Projection",
    "REPORT_SECTIONS",
    "RESULT_SCHEMA_VERSION",
    "RefusedSet",
    "ReportLinks",
    "SECTION_DATA_GAPS",
    "STATUS_FEASIBLE",
    "STATUS_INFEASIBLE",
    "STATUS_OPTIMAL",
    "STATUS_UNKNOWN",
    "SearchModel",
    "Solution",
    "SolverExecutionError",
    "SolverMissingError",
    "SolverUnloadableError",
    "TABLE_MISSED_REASON",
    "UNSIZED_EXTERNAL_INTERFACE",
    "UNSIZED_NO_MAPPING",
    "UNSIZED_SHAPE",
    "UNSIZED_UNDECLARED",
    "ZERO_RULE_REASON",
    "candidate_order",
    "link_sets",
    "load_config",
    "move_set_key",
    "moves_of",
    "parse_config",
    "read_projection",
    "read_report_links",
    "render_markdown",
    "result_document",
    "result_json",
    "run_allocation",
    "runnable_kind",
    "solve_curve",
    "summary_line",
    "write_move_set",
]
