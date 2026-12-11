"""The allocation experiment's report and its run.

``result.json``, the ``report.md`` rendered from it, and :func:`run_allocation`, which runs the
experiment and writes both.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from swcraft_tools import experiment_frame
from swcraft_tools._version import __version__
from swcraft_tools.allocation.config import (
    AllocationConfig,
    ConfigFileUnreadableError,
    ExperimentError,
    ModelRefusedError,
    check_config_names,
    load_config,
)
from swcraft_tools.allocation.projection import CoreLoad, FreedomRow, Link, Projection, read_projection
from swcraft_tools.allocation.search import (
    ENUMERATION_CUT_SHORT,
    Curve,
    Move,
    RefusedSet,
    Solution,
    TaskEdit,
    move_set_key,
    solve_curve,
)
from swcraft_tools.model_state import load_model_state
from swcraft_tools.project import (
    EXPERIMENT_REPORT_FILENAME,
    EXPERIMENT_RESULT_FILENAME,
    SwcraftProject,
    experiment_default_directory,
    experiment_output_directory,
    project_relative_name,
)
from swcraft_tools.resource_analysis import (
    exact,
    format_decimal,
    format_percent,
)
from swcraft_tools.validator import check_cross_layer_consistency

# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------

#: The version of ``result.json``'s shape; a change a reader of the file must know about moves it.
RESULT_SCHEMA_VERSION = 1

#: The two files of a run, written under ``<dist_root>/experiments/<name>/``.
REPORT_FILENAME = EXPERIMENT_REPORT_FILENAME
RESULT_FILENAME = EXPERIMENT_RESULT_FILENAME

#: The report's sections, each heading named once and rendered from here.
SECTION_FINGERPRINT = "Fingerprint"
SECTION_CURRENT_STATE = "Current state"
SECTION_FREEDOM_TABLE = "Freedom table"
SECTION_CURVE = "Curve"
SECTION_CANDIDATES = "Candidates"
SECTION_DROPPED = "Dropped move sets"
SECTION_DATA_GAPS = "Data gaps and assumptions"
#: The sections in the report's order.
REPORT_SECTIONS: tuple[str, ...] = (
    SECTION_FINGERPRINT,
    SECTION_CURRENT_STATE,
    SECTION_FREEDOM_TABLE,
    SECTION_CURVE,
    SECTION_CANDIDATES,
    SECTION_DROPPED,
    SECTION_DATA_GAPS,
)

#: The unit of every volume, link cost and objective the report states.
VOLUME_UNIT = "bytes x Hz"
#: A table cell or a figure with no value.
ABSENT_CELL = "—"

TOLERANCE_CLAIM = "within tolerance of the proved optimum"
NO_TOLERANCE_CLAIM = "not proved — no tolerance claim"

#: The assumptions every report states, whatever the model.
STANDING_ASSUMPTIONS: tuple[str, ...] = (
    "a runnable costs the same on every core: its declared wcet is not scaled by the target core",
    f"{VOLUME_UNIT} is not a transport cost: it is the logical volume a link carries, never a bus or a "
    "communication-stack cost",
    "sizes are logical: bits from the base type's size over 8; alignment, padding and every transport "
    "overhead (headers, serialisation, protection) are excluded",
    "client-server calls are counted, never costed",
    "memory stays where it is: a memory only bounds where a component may move",
    "no task is created, moved whole or re-budgeted: each candidate states the wcet edit of every task "
    "it touches and applies none",
    "an advisory core's breach is reported and never constrained",
)


@dataclass(frozen=True)
class Fingerprint:
    """What a report was computed from: the model's layer files and the two versions (the parameters beside them).

    The digest is taken right after ``load_model_state`` reads the model, before
    the gate, the projection and the solve. **What it does not reach:** the run
    reads the project's files again after it (the gate, the budget analysis,
    every candidate's scratch copy), so a file changed while the run is under
    way can enter a figure the digest does not describe. The digest is a record
    of the files at the read, not a lock on them.
    """

    #: ``sha256:`` over the framed ``(storage name, length, sha256)`` records of every layer file read.
    model_digest: str
    files: int
    swcraft_version: str
    solver_version: str


def _figure(value: Fraction | int) -> int | dict[str, int]:
    """An exact figure for ``result.json``: an integer, or a rational ``{"n": ..., "d": ...}`` -- never a float."""
    value = Fraction(value)
    if value.denominator == 1:
        return value.numerator
    return {"n": value.numerator, "d": value.denominator}


def _exact_figure(value: int | Mapping[str, int]) -> Fraction:
    """The exact value of a ``result.json`` figure (:func:`_figure`'s inverse)."""
    return Fraction(value) if isinstance(value, int) else Fraction(value["n"], value["d"])


def _shown(value: int | Mapping[str, int] | None) -> str:
    """A volume or a parameter of ``result.json`` as ``report.md`` shows it: ``format_decimal``'s rule.

    Two decimals truncated downward, never rounded, with ``~`` before a value two
    decimals cannot express, so a shown figure never reads higher than the exact
    one ``result.json`` holds.
    """
    return ABSENT_CELL if value is None else format_decimal(_exact_figure(value))


def _shown_share(value: int | Mapping[str, int]) -> str:
    """A core's load or threshold, a share of the core, as a percentage: ``format_percent``, the budget report's."""
    return format_percent(_exact_figure(value))


def _milliseconds(seconds: float) -> int:
    return round(seconds * 1000)


def _load_entry(load: CoreLoad) -> dict[str, Any]:
    return {
        "core": load.core,
        "enforcement": load.enforcement,
        "load": _figure(load.load),
        "threshold": _figure(load.threshold),
        "breached": load.breached,
    }


def _link_entry(link: Link) -> dict[str, Any]:
    return {
        "connector": link.connector,
        "sender": link.sender,
        "senderPort": link.sender_port,
        "receiver": link.receiver,
        "receiverPort": link.receiver_port,
        "element": link.element,
        "cost": _figure(link.cost),
    }


def _move_entry(move: Move, partitions: Mapping[str, str | None]) -> dict[str, Any]:
    return {
        "component": move.component,
        "source": move.source,
        "sourceCore": partitions.get(move.source),
        "target": move.target,
        "targetCore": partitions.get(move.target),
        "runnables": [
            {"runnable": runnable_name, "sourceTask": source_task, "targetTask": target_task}
            for runnable_name, source_task, target_task in move.runnables
        ],
    }


def _edit_entry(edit: TaskEdit) -> dict[str, Any]:
    return {
        "task": edit.task,
        "partition": edit.partition,
        "original": edit.original,
        "outgoing": edit.outgoing_text,
        "incoming": edit.incoming_text,
        "written": edit.written,
        "unchanged": edit.unchanged,
        "keptByZeroRule": edit.kept_by_zero_rule,
        "frees": edit.frees,
    }


def _solution_entry(solution: Solution, projection: Projection, curve: Curve) -> dict[str, Any]:
    touched = set(solution.touched_cores)
    return {
        "objective": _figure(solution.objective),
        "moves": [_move_entry(move, projection.partitions) for move in solution.moves],
        "loads": {
            "before": [_load_entry(load) for load in projection.loads if load.core in touched],
            "after": [_load_entry(load) for load in solution.loads if load.core in touched],
        },
        "volume": {"before": _figure(curve.current), "after": _figure(solution.objective)},
        "linksSplit": [_link_entry(link) for link in solution.links_split],
        "linksJoined": [_link_entry(link) for link in solution.links_joined],
        "calls": {"before": projection.current_calls, "after": solution.calls},
        "edits": [_edit_entry(edit) for edit in solution.edits],
        "advisoryBreaches": list(solution.advisory_breaches),
    }


def _table_entry(row: FreedomRow) -> dict[str, Any]:
    placement = row.placement
    return {
        "component": placement.component,
        "level": placement.level,
        "partition": placement.partition,
        "core": placement.core,
        "free": placement.free,
        "notFree": list(placement.reasons),
        "targets": [
            {
                "partition": target.partition,
                "core": target.core,
                "class": target.klass,
                "unrated": target.unrated,
                "reasons": [
                    {"class": reason.klass, "rule": reason.rule, "text": reason.text, "opens": reason.opens}
                    for reason in target.reasons
                ],
                "targetTasks": dict(sorted(target.target_tasks.items())),
            }
            for target in row.targets
        ],
    }


def _dropped(curve: Curve) -> list[tuple[int, RefusedSet]]:
    """Every dropped move set, once each, with the curve point it was found at."""
    seen: set[tuple[tuple[str, str, str], ...]] = set()
    dropped: list[tuple[int, RefusedSet]] = []
    found = [(point.n, refused) for point in curve.points for refused in point.refused]
    found.extend((curve.candidates_at, refused) for refused in curve.refused)
    for n, refused in found:
        key = move_set_key(refused.moves)
        if key not in seen:
            seen.add(key)
            dropped.append((n, refused))
    return dropped


def summary_line(experiment: AllocationConfig, projection: Projection, curve: Curve) -> str:
    """The one line the command prints and the report opens with: the volume now, each point, the candidates.

    Three runs end without a candidate and are still successful runs: *no free
    component* (nothing can move), *no improvement at any N* (no point's checked
    move set brings the volume below the current one -- decided on the volume,
    never on whether anything moved) and *no checked move set at any N* (no
    point carries one: every point ``unknown`` or ``infeasible``, which claims
    no finding about the model).
    """
    head = f"Experiment '{experiment.name}': inter-partition volume {format_decimal(curve.current)} {VOLUME_UNIT} now"
    if not any(row.placement.free for row in projection.table):
        return f"{head}; no free component, so nothing can move."
    points = "; ".join(
        f"N = {point.n}: "
        + (format_decimal(point.solution.objective) if point.solution is not None else "no move set")
        + f" ({point.status})"
        for point in curve.points
    )
    if all(point.solution is None for point in curve.points):
        return f"{head}; no checked move set at any N ({points})."
    if not any(point.solution is not None and point.solution.objective < curve.current for point in curve.points):
        return f"{head}; no improvement at any N ({points})."
    count = len(curve.candidates)
    return f"{head}; {points}; {count} candidate{'' if count == 1 else 's'} at N = {curve.candidates_at}."


def _parameters(experiment: AllocationConfig, output: str) -> dict[str, Any]:
    """The effective configuration in the file's own shape, every default filled in.

    *output* is the report directory as resolved, made project-relative -- never
    the ``output`` the file wrote, which may spell the same directory otherwise.
    Every key is spelled here, never dumped from the model.
    """
    return {
        "name": experiment.name,
        "output": output,
        "search": {
            "max_moves": experiment.search.max_moves,
            "candidates": experiment.search.candidates,
            "candidates_at": experiment.search.candidates_at,
            "tolerance": _figure(exact(experiment.search.tolerance)),
            "time_limit_s": _figure(exact(experiment.search.time_limit_s)),
        },
        "constraints": {
            "locked": sorted(experiment.constraints.locked),
            "allowed_partitions": {
                name: list(allowed) for name, allowed in sorted(experiment.constraints.allowed_partitions.items())
            },
        },
    }


def _gaps(projection: Projection, curve: Curve) -> list[str]:
    gaps = list(STANDING_ASSUMPTIONS)
    gaps.append(
        f"the constant C0 = {format_decimal(curve.constant)} {VOLUME_UNIT} is the cost of the crossing links "
        "whose crossing no admissible move changes; every objective this report states includes it once"
    )
    gaps.extend(projection.data_gaps)
    net = [
        f"{row.placement.component}.{each.runnable}"
        for row in projection.table
        for each in row.placement.runnables
        if each.budget is not None and each.wcet_type == "net"
    ]
    if net:
        gaps.append(f"budgets declared net, whose external calls no load counts: {', '.join(net)}")
    gaps.extend(
        f"a time limit cut the search at N = {point.n} short: its status and move set may differ on another run "
        "or another machine"
        for point in curve.points
        if point.cut_short
    )
    if curve.enumeration == ENUMERATION_CUT_SHORT:
        gaps.append(
            f"a time limit cut the candidate enumeration at N = {curve.candidates_at} short: the candidate list "
            "may differ on another run or another machine"
        )
    solutions = [
        *(point.solution for point in curve.points if point.solution is not None),
        *(candidate.solution for candidate in curve.candidates),
    ]
    breaches = {core for solution in solutions for core in solution.advisory_breaches}
    breaches |= {load.core for load in projection.loads if load.advisory_breached}
    gaps.extend(
        f"advisory core '{core}' is over its threshold in a state this report states: reported, not constrained"
        for core in sorted(breaches)
    )
    return gaps


def result_document(
    experiment: AllocationConfig,
    projection: Projection,
    curve: Curve,
    fingerprint: Fingerprint,
    *,
    output: str,
    configuration: dict[str, Any] | None,
) -> dict[str, Any]:
    """``result.json``'s document: every figure an integer, a rational or a budget text, timing in ms.

    The budget figures of a task edit (``original``, ``outgoing``, ``incoming``,
    ``written``, ``frees``) are texts in the model's own spelling (``1500us``).

    The record of the run: ``kind`` (the configuration class's own, never a key of
    the file), and under ``fingerprint`` the *configuration* --
    ``{"file", "insideProject", "sha256"}``, the file named project-relative or,
    outside the project, by its file name alone; ``None`` for a run on the
    defaults -- and the effective parameters, with *output* the report directory
    made project-relative. Those two are the document's only paths, both
    relative: no absolute path, and no path to a model file.
    """
    return {
        "schemaVersion": RESULT_SCHEMA_VERSION,
        "name": experiment.name,
        "kind": experiment.kind,
        "summary": summary_line(experiment, projection, curve),
        "fingerprint": {
            "model": fingerprint.model_digest,
            "files": fingerprint.files,
            "swcraft": fingerprint.swcraft_version,
            "solver": fingerprint.solver_version,
            "configuration": configuration,
            "parameters": _parameters(experiment, output),
        },
        "currentState": {
            "loads": [_load_entry(load) for load in projection.loads],
            "volume": _figure(curve.current),
            "calls": projection.current_calls,
        },
        "freedomTable": [_table_entry(row) for row in projection.table],
        "constant": _figure(curve.constant),
        "lastSolved": curve.last_solved,
        "curve": [
            {
                "n": point.n,
                "status": point.status,
                "cutShort": point.cut_short,
                "solution": None if point.solution is None else _solution_entry(point.solution, projection, curve),
                "milliseconds": _milliseconds(point.seconds),
            }
            for point in curve.points
        ],
        "candidates": {
            "at": curve.candidates_at,
            "enumeration": curve.enumeration,
            "toleranceBound": curve.tolerance_bound,
            "items": [
                {
                    "tolerance": TOLERANCE_CLAIM if candidate.within_tolerance else NO_TOLERANCE_CLAIM,
                    **_solution_entry(candidate.solution, projection, curve),
                }
                for candidate in curve.candidates
            ],
        },
        "dropped": [
            {
                "foundAt": n,
                "moves": [_move_entry(move, projection.partitions) for move in refused.moves],
                "rules": list(refused.rules),
                "reason": refused.reason,
                "messages": list(refused.messages),
            }
            for n, refused in _dropped(curve)
        ],
        "dataGaps": _gaps(projection, curve),
        "milliseconds": _milliseconds(curve.seconds),
    }


@dataclass(frozen=True)
class ReportLinks:
    """Where ``report.md`` links a name to: element name -> its model file, relative to the report directory.

    Three mappings, one per layer a linked name belongs to: the component
    types (``swc``), the tasks (``tasks``) and the partitions (``hardware``).
    Each target is POSIX-spelled with every segment percent-encoded, so a
    Markdown preview opens it from the report directory. A name with no target
    is rendered as plain text. Presentation only: ``result.json`` carries none
    of it.
    """

    components: Mapping[str, str] = field(default_factory=dict)
    tasks: Mapping[str, str] = field(default_factory=dict)
    partitions: Mapping[str, str] = field(default_factory=dict)


#: No links: ``report.md`` exactly as ``result.json``'s document renders it.
_NO_LINKS = ReportLinks()


def read_report_links(model_root: str | Path, directory: Path) -> ReportLinks:
    """The links ``report.md`` written under *directory* carries, for the model under *model_root* as it is now.

    What this does not reach: a report copied elsewhere has dead links, and a link
    names the file that declared the element at this scan (after the solve).
    """
    root = Path(model_root)
    return ReportLinks(
        components=experiment_frame.layer_link_targets(root, "swc", directory),
        tasks=experiment_frame.layer_link_targets(root, "tasks", directory),
        partitions=experiment_frame.layer_link_targets(root, "hardware", directory),
    )


def _linked(name: str, targets: Mapping[str, str]) -> str:
    """*name* as ``[name](target)`` when *targets* has one for it, else *name* unchanged."""
    target = targets.get(name)
    return name if target is None else f"[{name}]({target})"


def _cell(value: object) -> str:
    """A table cell: ``|`` escaped, an absent value as an em dash."""
    if value is None or value == "":
        return ABSENT_CELL
    return str(value).replace("|", "\\|")


def _table(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines.extend("| " + " | ".join(_cell(value) for value in row) + " |" for row in rows)
    return [*lines, ""]


def _moves_text(moves: Sequence[Mapping[str, Any]]) -> str:
    return "; ".join(f"{move['component']}: {move['source']} -> {move['target']}" for move in moves) or "none"


#: The parameters ``result.json`` holds as exact figures, by dotted key; every other one is a count or a list.
_FIGURE_PARAMETERS = ("search.tolerance", "search.time_limit_s")

#: The configuration's two sections, in the file's order: ``report.md`` lists their keys dotted.
_PARAMETER_SECTIONS = ("search", "constraints")


def _parameter_text(key: str, value: Any) -> str:
    """One parameter as ``report.md`` shows it, rendered by its dotted key and never by the shape of its value."""
    if key in _FIGURE_PARAMETERS:
        return _shown(value)
    if key == "constraints.allowed_partitions":
        return "; ".join(f"{name}: {', '.join(allowed)}" for name, allowed in value.items()) or "none"
    if key == "constraints.locked":
        return ", ".join(value) or "none"
    return str(value)


def _configuration_text(configuration: Mapping[str, Any] | None) -> str:
    """The Fingerprint's ``Configuration:`` value: the file and its digest, or the defaults."""
    if configuration is None:
        return "defaults, no configuration file"
    where = "" if configuration["insideProject"] else " (outside the project directory)"
    return f"`{configuration['file']}`{where}, {configuration['sha256']}"


def _edit_text(edit: Mapping[str, Any]) -> str:
    if edit["keptByZeroRule"]:
        return (
            f"keep {edit['original']} (the zero rule: no declared runnable budget is left in it, and the moves "
            f"free {edit['frees']})"
        )
    if edit["unchanged"]:
        return f"unchanged at {edit['original']} (the moves in and out cancel)"
    return f"{edit['original']} -> {edit['written']} (-{edit['outgoing']} +{edit['incoming']})"


def _solution_lines(entry: Mapping[str, Any], report_links: ReportLinks) -> list[str]:
    lines: list[str] = []
    for move in entry["moves"]:
        component = _linked(move["component"], report_links.components)
        source, target = (
            _linked(move["source"], report_links.partitions),
            _linked(move["target"], report_links.partitions),
        )
        lines.append(
            f"- **{component}**: partition {source} (core {_cell(move['sourceCore'])}) -> "
            f"partition {target} (core {_cell(move['targetCore'])})"
        )
        lines.extend(
            f"  - runnable {each['runnable']}: task {_linked(each['sourceTask'], report_links.tasks)} -> "
            f"task {_linked(each['targetTask'], report_links.tasks)}"
            for each in move["runnables"]
        )
    lines.append("")
    lines.append(
        f"Inter-partition volume: {_shown(entry['volume']['before'])} -> "
        f"{_shown(entry['volume']['after'])} {VOLUME_UNIT}. Inter-partition calls: "
        f"{entry['calls']['before']} -> {entry['calls']['after']}."
    )
    lines.append("")
    before = {load["core"]: load for load in entry["loads"]["before"]}
    after = {load["core"]: load for load in entry["loads"]["after"]}
    rows = [
        [
            core,
            _shown_share(before[core]["load"]) if core in before else ABSENT_CELL,
            _shown_share(after[core]["load"]) if core in after else ABSENT_CELL,
            _shown_share((after.get(core) or before[core])["threshold"]),
        ]
        for core in sorted(set(before) | set(after))
    ]
    if rows:
        lines.extend(_table(("Touched core", "Load before", "Load after", "Threshold"), rows))
    for heading, links in (
        ("Links that become inter-partition", entry["linksSplit"]),
        ("Links that cease to be inter-partition", entry["linksJoined"]),
    ):
        if links:
            lines.append(f"{heading}:")
            lines.extend(
                f"- {link['sender']}.{link['senderPort']} -> {link['receiver']}.{link['receiverPort']} "
                f"({link['element']}): {_shown(link['cost'])} {VOLUME_UNIT}"
                for link in links
            )
            lines.append("")
    if entry["edits"]:
        lines.append("What applying the move takes, one wcet edit per touched task:")
        lines.extend(
            f"- task {_linked(edit['task'], report_links.tasks)} (partition {edit['partition']}): "
            f"wcet {_edit_text(edit)}"
            for edit in entry["edits"]
        )
        lines.append("")
    if entry["advisoryBreaches"]:
        lines.append(
            "Advisory cores over their threshold after the moves (reported, not constrained): "
            + ", ".join(entry["advisoryBreaches"])
        )
        lines.append("")
    return lines


def _freedom_rows(document: Mapping[str, Any], report_links: ReportLinks) -> list[list[object]]:
    rows: list[list[object]] = []
    for row in document["freedomTable"]:
        component = _linked(row["component"], report_links.components)
        where = f"{_cell(row['partition'])} (core {_cell(row['core'])})"
        if not row["free"]:
            rows.append([component, row["level"], where, ABSENT_CELL, "not free", "; ".join(row["notFree"])])
            continue
        if not row["targets"]:
            rows.append([component, row["level"], where, ABSENT_CELL, "no other partition", ""])
        for target in row["targets"]:
            reasons = "; ".join(
                reason["text"] + (f" ({reason['rule']})" if reason["rule"] else "") + f"; opens: {reason['opens']}"
                for reason in target["reasons"]
            )
            if target["unrated"] and not target["reasons"]:
                reasons = "an unrated partition (an assumption, listed below)"
            target_where = f"{target['partition']} (core {_cell(target['core'])})"
            rows.append([component, row["level"], where, target_where, target["class"], reasons])
    return rows


def _heading(section: str) -> list[str]:
    """A section's heading line and the blank line after it."""
    return [f"## {section}", ""]


def render_markdown(document: Mapping[str, Any], report_links: ReportLinks | None = None) -> str:
    """``report.md``, rendered from ``result.json``'s *document* -- the one content of the two files.

    With *report_links* a component's name in the freedom table's *Component*
    column and in each candidate's move line, a move's source and target
    partition, a runnable's source and target task and the task of each
    ``wcet`` edit line link to their model files; every other cell and line is
    the same text. Without it, nothing links.
    """
    report_links = _NO_LINKS if report_links is None else report_links
    fingerprint = document["fingerprint"]
    current = document["currentState"]
    candidates = document["candidates"]
    lines: list[str] = [f"# Allocation experiment `{document['name']}`", "", document["summary"], ""]

    parameters = fingerprint["parameters"]
    lines += _heading(SECTION_FINGERPRINT)
    lines.append(f"- Kind: {document['kind']}")
    lines.append(f"- Configuration: {_configuration_text(fingerprint['configuration'])}")
    lines.append(f"- Output: `{parameters['output']}`")
    lines.append(f"- Model: `{fingerprint['model']}` over {fingerprint['files']} layer files")
    lines.append(f"- SWCraft: {fingerprint['swcraft']}")
    lines.append(f"- Solver: SciPy {fingerprint['solver']}")
    # `name` and `output` are not repeated as parameter lines: the title carries the one, `Output:` the other.
    lines.extend(
        f"- {section}.{key}: {_parameter_text(f'{section}.{key}', value)}"
        for section in _PARAMETER_SECTIONS
        for key, value in parameters[section].items()
    )
    lines.append("")

    lines += _heading(SECTION_CURRENT_STATE)
    load_rows = [
        [
            load["core"],
            load["enforcement"],
            _shown_share(load["load"]),
            _shown_share(load["threshold"]),
            "over" if load["breached"] else "",
        ]
        for load in current["loads"]
    ]
    lines.extend(_table(("Core", "Enforcement", "Load", "Threshold", "Breach"), load_rows))
    lines.append(f"Inter-partition volume: {_shown(current['volume'])} {VOLUME_UNIT}.")
    lines.append(f"Inter-partition calls: {current['calls']}.")
    lines.append("")

    lines += _heading(SECTION_FREEDOM_TABLE)
    lines.extend(
        _table(("Component", "Level", "Partition", "Target", "Class", "Reasons"), _freedom_rows(document, report_links))
    )

    lines += _heading(SECTION_CURVE)
    lines.append(
        f"N = 0, the current state: {_shown(current['volume'])} {VOLUME_UNIT}. Every objective includes "
        f"the constant C0 = {_shown(document['constant'])} {VOLUME_UNIT} once."
    )
    lines.append("")
    curve_rows = [
        [
            point["n"],
            point["status"],
            _shown(point["solution"]["objective"]) if point["solution"] else ABSENT_CELL,
            _moves_text(point["solution"]["moves"]) if point["solution"] else ABSENT_CELL,
            "cut short by the time limit: may differ on another run" if point["cutShort"] else "",
        ]
        for point in document["curve"]
    ]
    lines.extend(_table(("N", "Status", f"Objective ({VOLUME_UNIT})", "Moves", "Note"), curve_rows))
    last, max_moves = document["lastSolved"], parameters["search"]["max_moves"]
    if last < max_moves:
        above = f"N = {last + 1}" if last + 1 == max_moves else f"N = {last + 1} … {max_moves}"
        lines.append(
            f"{above}: the same as N = {last} (no component left to move: a move set never moves more "
            "components than the search may move, so a larger N allows nothing new)."
        )
        lines.append("")

    lines += _heading(SECTION_CANDIDATES)
    if candidates["items"]:
        ended = f" The enumeration ended: {candidates['enumeration']}." if candidates["enumeration"] else ""
        lines.append(f"At N = {candidates['at']}.{ended}")
        lines.append("")
        for index, item in enumerate(candidates["items"], start=1):
            lines.append(f"### Candidate {index}: {_shown(item['objective'])} {VOLUME_UNIT} ({item['tolerance']})")
            lines.append("")
            lines.extend(_solution_lines(item, report_links))
    else:
        lines.append(f"None at N = {candidates['at']}.")
        lines.append("")

    lines += _heading(SECTION_DROPPED)
    if document["dropped"]:
        lines.extend(
            f"- at N = {dropped['foundAt']}: {_moves_text(dropped['moves'])}; {dropped['reason']} "
            f"({', '.join(dropped['rules']) or '; '.join(dropped['messages'])})"
            for dropped in document["dropped"]
        )
    else:
        lines.append("None: every move set the search proposed passed check-model on its copy.")
    lines.append("")

    lines += _heading(SECTION_DATA_GAPS)
    lines.extend(f"- {gap}" for gap in document["dataGaps"])
    lines.append("")
    return "\n".join(lines)


def result_json(document: Mapping[str, Any]) -> str:
    """``result.json``'s text: two-space indentation, non-ASCII kept, one final newline."""
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AllocationRun:
    """One completed run: its document and the two files it wrote."""

    document: dict[str, Any]
    report_path: Path
    result_path: Path

    @property
    def summary(self) -> str:
        return str(self.document["summary"])


def run_allocation(project: SwcraftProject, config_path: str | Path | None) -> AllocationRun:
    """Read the model, refuse one ``check-model`` refuses, read the configuration, check it, solve, write.

    In that order, and **nothing is written** before the last step: a project that cannot be read and
    every refusal and failure below raise first. *config_path* is resolved against the current
    directory; ``None`` runs the defaults, the same configuration as an empty file. The report
    directory is ``<dist_root>/experiments/<name>/`` (created if absent), or the directory the
    configuration's ``output`` names. ``result.json``'s only paths are the configuration file and the report directory,
    both project-relative (the configuration by its file name alone when outside the project).

    The last step writes both files before it replaces either, ``result.json`` first, so a failed write
    leaves the previous pair as it was. A rename the operating system refuses between the two (a
    ``report.md`` held open on Windows) leaves the new ``result.json`` beside the previous
    ``report.md`` and exits 1; nothing locks the directory against two concurrent runs.

    Raises:
        ModelRefusedError: ``check_cross_layer_consistency`` has error findings (their count named;
            a warning refuses nothing).
        ConfigFileUnreadableError: the configuration file cannot be read.
        ExperimentError: the configuration, a name it uses or its ``output`` is refused.
        SolverMissingError: ``scipy`` cannot be imported (its subclass: it cannot be loaded).
        NotRepresentableError: the experiment does not fit the solver's integers.
        SolverExecutionError: the solver answered an error status or an inexact solution.
    """
    model_root = project.resolved_model_root
    state = load_model_state(model_root)
    # Hashed right after the read the projection is built from, never after the solve.
    digest, files = experiment_frame.model_digest(model_root)
    consistency = check_cross_layer_consistency(str(model_root), project.resolved_arxml_version)
    if not consistency.consistent:
        raise ModelRefusedError(len(consistency.issues))
    configuration: dict[str, Any] | None = None
    if config_path is None:
        experiment = AllocationConfig()
    else:
        try:
            experiment, config_digest = load_config(config_path)
        except OSError as exc:
            raise ConfigFileUnreadableError(
                f"the configuration file cannot be read: {exc.strerror or type(exc).__name__}"
            ) from None
        except UnicodeDecodeError:
            raise ConfigFileUnreadableError("the configuration file cannot be read: it is not UTF-8 text") from None
        relative = project_relative_name(project, config_path)
        configuration = {
            "file": Path(config_path).name if relative is None else relative,
            "insideProject": relative is not None,
            "sha256": config_digest,
        }
    # Checked before the report directory is resolved; `read_projection` checks again.
    check_config_names(experiment, state)
    try:
        if experiment.output is None:
            directory = experiment_default_directory(
                project, f"{experiment_frame.EXPERIMENTS_DIRECTORY}/{experiment.name}"
            )
        else:
            directory = experiment_output_directory(project, experiment.output)
    except ValueError as exc:
        raise ExperimentError(str(exc)) from None
    # Both refuse a directory outside the project, so this raises only on a broken invariant, never records "".
    output = directory.relative_to(project.resolved_project_root).as_posix()
    projection = read_projection(model_root, experiment, state)
    curve = solve_curve(model_root, projection, experiment, project.resolved_arxml_version)
    fingerprint = Fingerprint(digest, files, __version__, curve.solver_version)
    document = result_document(experiment, projection, curve, fingerprint, output=output, configuration=configuration)
    report_path = directory / REPORT_FILENAME
    result_path = directory / RESULT_FILENAME
    linked = read_report_links(model_root, directory)
    experiment_frame.write_report_files(
        directory, ((result_path, result_json(document)), (report_path, render_markdown(document, linked)))
    )
    return AllocationRun(document=document, report_path=report_path, result_path=result_path)
