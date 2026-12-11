"""The test tables: the component and scheduling facts a test side verifies against.

``swcraft generate test-tables`` writes two grouped tables, a manifest and an orphan file into
``<dist_root>/test-tables/`` (:func:`generate_test_tables`; :func:`build_test_tables` builds them in memory).
``components.csv`` holds a ``component`` group row per type followed by a ``runnable`` row per runnable;
``scheduling.csv`` a ``task`` group row per task followed by an ``entry`` row per task entry, in list order.

**Rows.** ``row_id`` holds names (``component:<Type>``, ``runnable:<Type>:<Runnable>``, ``task:<Task>``,
``entry:<Task>:<occurrence>:<Runnable>``), its prefix the row's kind (:func:`row_kind_of`); ``row_uuid`` is the
one stored ``uuid`` of the element the row stands for, verbatim. A row's identity is its ``row_uuid``. A column
belongs to one row kind or to both (:data:`ROW_KINDS`, the manifest); a column of the other kind is empty.

**Cells** are text: a structure canonical JSON, a float ``json.dumps``'s, a boolean ``true``/``false``; a list of
paths or entries one item per line, joined by ``\\n``. An empty cell of the row's kind means "not declared in the
model". :func:`facts_hash` hashes the row's fact columns (:data:`_FACT_COLUMNS`) and identity facts
(:data:`_IDENTITY_FACTS`): what a name stands for is hashed by UUID, so a rename moves no hash unless it changes
an entry point (a runnable row without ``symbol``).

**Annotations** (:func:`read_annotations`) join a row by ``row_uuid`` alone. An acceptance pinned to the row's
current hash is ``accepted``/``rejected``, to another ``stale``; an annotation no row joins, a retired table's
(``component-placement``, ``runnable-scheduling``) included, is carried in ``orphaned-annotations.csv``. A 2.0.0
``components.csv`` row stating a type's UUID joins its group row and turns ``stale``.

**Refused** before anything is written: a model ``check-model`` refuses, and an element a row needs (a type, runnable,
composition member on an occurrence path, task or task entry) holding no ``uuid``. Not reached by
:func:`build_test_tables` alone, which runs no gate: on a model ``check-model`` refuses, an entry the resolver refuses
is a row named by its selector as written, its target hashed as refused, and a runnable two tasks map keeps the first
task listed. No execution order (``position`` is the list's), dispatch, preemption, measured time (``wcet`` is a
budget), data flow, interfaces or memory access.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from swcraft_tools._version import __version__
from swcraft_tools.experiment_frame import write_report_files
from swcraft_tools.model_registry import current_registry
from swcraft_tools.model_view import ModelInput, ModelView, as_view
from swcraft_tools.project import (
    SwcraftProject,
    experiment_default_directory,
    path_contains,
    paths_overlap,
    resolved_path,
)
from swcraft_tools.scheduling_identity import Identity, SchedulingIdentities, identities_for, written_selector
from swcraft_tools.schema import (
    CallReturnedEvent,
    CompositionMember,
    DataEvent,
    DisabledMode,
    Hardware,
    InitEvent,
    OperationEvent,
    Runnable,
    SWComponent,
    Task,
    TaskRunnableRef,
    TimingEvent,
    core_of,
    hardware_by_name,
)
from swcraft_tools.validator import (
    ConsistencyIssue,
    check_cross_layer_consistency,
    effective_asil_levels,
    with_records,
)

__all__ = [
    "ACCEPTED",
    "COMPONENTS",
    "EMPTY_CELL",
    "FIELD_SIZE_LIMIT",
    "MANIFEST_FILE",
    "NOT_REVIEWED",
    "NO_PIN",
    "ORPHANS",
    "ORPHAN_COLUMNS",
    "REJECTED",
    "REPORT_DIRECTORY",
    "REVIEW_STATE",
    "REVISIONS",
    "SCHEDULING",
    "SCHEMA_VERSION",
    "STALE",
    "TABLE_ORDER",
    "TEST_COLUMNS",
    "Annotation",
    "Annotations",
    "AnnotationsError",
    "GeneratedTestTables",
    "IdentityFact",
    "Table",
    "TablesPartlyReplacedError",
    "TablesRefusedError",
    "TestTables",
    "annotations_location_refusal",
    "build_test_tables",
    "bundle_files",
    "canonical_json",
    "facts_digest",
    "facts_hash",
    "generate_test_tables",
    "manifest_json",
    "orphans_csv",
    "read_annotations",
    "review_counts",
    "row_kind_of",
    "table_csv",
]

#: The bundle's directory below ``dist_root``, one of ``project.REPORT_DIRECTORIES``.
REPORT_DIRECTORY = "test-tables"
#: The bundle's manifest file.
MANIFEST_FILE = "manifest.json"
#: The bundle's schema version: a new table or column is a minor, a changed meaning a major.
SCHEMA_VERSION = "3.0.0"

#: The two tables' file stems, in the manifest's order.
COMPONENTS = "components"
SCHEDULING = "scheduling"
TABLE_ORDER = (COMPONENTS, SCHEDULING)
#: The tables no longer generated: a file of one is read, and every annotation in it is an orphan.
RETIRED_TABLES = ("component-placement", "runnable-scheduling")

#: The row kinds, a table's group row first.
_COMPONENT, _RUNNABLE, _TASK, _ENTRY = "component", "runnable", "task", "entry"
ROW_KINDS: Mapping[str, tuple[str, str]] = {COMPONENTS: (_COMPONENT, _RUNNABLE), SCHEDULING: (_TASK, _ENTRY)}

#: Each table's semantic revision: raised when a column keeps its name but
#: changes its meaning, so every acceptance of that table turns stale.
REVISIONS: Mapping[str, int] = {COMPONENTS: 1, SCHEDULING: 1}

#: The test side's columns, after SWCraft's own on every table.
TEST_COLUMNS = ("verification_method", "comment", "accepted", "accepted_facts_hash")
#: SWCraft's computed review state, the last column of every table.
REVIEW_STATE = "review_state"
#: The review states, as ``review_state`` writes them.
NOT_REVIEWED = "not-reviewed"
ACCEPTED = "accepted"
REJECTED = "rejected"
STALE = "stale"
#: The pin written when an acceptance names no facts: it matches no hash, so the
#: row stays ``stale`` until the test side clears it and so re-accepts the
#: current facts.
NO_PIN = "none"
#: The ``accepted`` values, after stripping and lower-casing; empty accepts nothing.
_ACCEPTED_VALUES: Mapping[str, str] = {"yes": ACCEPTED, "no": REJECTED}

#: The orphan file's stem and its columns.
ORPHANS = "orphaned-annotations"
ORPHAN_COLUMNS = ("table", "row_id", "row_uuid", *TEST_COLUMNS)

#: The occurrence an ``swc`` entry of a type with no occurrence is written as, and that type's ``mapped`` line.
_NOT_IN_COMPOSITION = "not-in-composition"
#: The separator of a ``mapped`` line.
_ARROW = " → "

#: One identity fact's value: a UUID, a name, or a JSON list of them.
IdentityFact = str | list[Any] | None

#: Each table's SWCraft-owned columns, in file order.
_SWCRAFT_COLUMNS: Mapping[str, tuple[str, ...]] = {
    COMPONENTS: (
        "row_id",
        "row_uuid",
        "kind",
        "external",
        "asil_declared",
        "asil_effective",
        "memory",
        "satisfies",
        "occurrences",
        "symbol",
        "events",
        "min_start_interval_s",
        "concurrent",
        "wcet",
        "wcet_type",
        "mapped",
        "description",
        "source_ref",
        "facts_hash",
    ),
    SCHEDULING: (
        "row_id",
        "row_uuid",
        "period_s",
        "priority",
        "partition",
        "core",
        "wcet",
        "position",
        "component",
        "description",
        "source_ref",
        "facts_hash",
    ),
}

#: The columns of one row kind only, by table; every other column belongs to both.
_ONE_KIND: Mapping[str, Mapping[str, str]] = {
    COMPONENTS: {
        **dict.fromkeys(
            ("kind", "external", "asil_declared", "asil_effective", "memory", "satisfies", "occurrences", "source_ref"),
            _COMPONENT,
        ),
        **dict.fromkeys(
            ("symbol", "events", "min_start_interval_s", "concurrent", "wcet", "wcet_type", "mapped"), _RUNNABLE
        ),
    },
    SCHEDULING: {
        **dict.fromkeys(("period_s", "priority", "partition", "core", "wcet", "description", "source_ref"), _TASK),
        **dict.fromkeys(("position", "component"), _ENTRY),
    },
}

#: The columns each ``(table, row kind)`` hashes as cells: never a name, never another kind's column.
_FACT_COLUMNS: Mapping[tuple[str, str], tuple[str, ...]] = {
    (COMPONENTS, _COMPONENT): (
        "kind",
        "external",
        "asil_declared",
        "asil_effective",
        "memory",
        "satisfies",
        "description",
    ),
    (COMPONENTS, _RUNNABLE): (
        "symbol",
        "events",
        "min_start_interval_s",
        "concurrent",
        "wcet",
        "wcet_type",
        "description",
    ),
    (SCHEDULING, _TASK): ("period_s", "priority", "partition", "core", "wcet", "description"),
    (SCHEDULING, _ENTRY): ("position",),
}

#: Each row kind's identity facts: what its name cells stand for, hashed by UUID, so a rename moves none of them.
_IDENTITY_FACTS: Mapping[str, tuple[str, ...]] = {
    _COMPONENT: ("occurrences",),
    _RUNNABLE: ("type", "effective_symbol", "mapped"),
    _TASK: (),
    _ENTRY: ("task", "target"),
}


def row_kind_of(row_id: str) -> str:
    """The kind *row_id* names: the part before its first ``:``."""
    return row_id.partition(":")[0]


def canonical_json(value: object) -> str:
    """*value* as canonical JSON: sorted keys, no spaces, non-ASCII kept as written."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _number(value: float | int) -> str:
    """A held number as ``json.dumps`` writes it: locale-independent, ``0.01`` and ``5``."""
    return json.dumps(value)


def _boolean(value: bool) -> str:
    return "true" if value else "false"


def _lines(items: Iterable[str]) -> str:
    """A multi-line cell: one item per line, no trailing line end."""
    return "\n".join(items)


def facts_hash(
    table: str, revision: int, identity: str, facts: Mapping[str, str], identity_facts: Mapping[str, IdentityFact]
) -> str:
    """The first 16 hex digits of sha256 over the row's canonical preimage.

    *identity* is the row's ``row_uuid``. Column **names** are in the preimage, so a renamed column moves every
    hash, and so does a raised *revision* with the values unchanged.
    """
    preimage = canonical_json(
        {
            "table": table,
            "revision": revision,
            "identity": identity,
            "facts": dict(facts),
            "identity_facts": dict(identity_facts),
        }
    )
    return hashlib.sha256(preimage.encode("utf-8")).hexdigest()[:16]


def _columns(name: str) -> tuple[str, ...]:
    """Table *name*'s columns in file order: SWCraft's, the test side's, the review state."""
    return (*_SWCRAFT_COLUMNS[name], *TEST_COLUMNS, REVIEW_STATE)


def _column_kinds(name: str, column: str) -> tuple[str, ...]:
    """The row kinds of table *name* the SWCraft-owned *column* belongs to."""
    one = _ONE_KIND[name].get(column)
    return (one,) if one is not None else ROW_KINDS[name]


@dataclass(frozen=True)
class Table:
    """One table: its stem, its revision, and its rows (column -> cell text)."""

    name: str
    revision: int
    rows: tuple[Mapping[str, str], ...]

    @property
    def file(self) -> str:
        stem = self.name
        return f"{stem}.csv"

    @property
    def columns(self) -> tuple[str, ...]:
        """Every column in file order: SWCraft's, the test side's, the review state."""
        return _columns(self.name)

    @property
    def fact_columns(self) -> dict[str, tuple[str, ...]]:
        """The columns :func:`facts_hash` reads, by row kind."""
        return {kind: _FACT_COLUMNS[(self.name, kind)] for kind in ROW_KINDS[self.name]}


@dataclass(frozen=True)
class TestTables:
    """The two tables, in :data:`TABLE_ORDER`, and the project they describe."""

    __test__ = False  # a pytest collector must not mistake the name for a test class

    tables: tuple[Table, ...]
    #: The manifest's ``name``, which ``manifest.json`` carries as ``project``.
    project: str = ""
    #: The annotations no row joined, each by :data:`ORPHAN_COLUMNS`, in :func:`_orphan_order`.
    orphans: tuple[Mapping[str, str], ...] = ()

    def table(self, name: str) -> Table:
        return next(table for table in self.tables if table.name == name)


def facts_digest(tables: Sequence[Table]) -> str:
    """The full sha256 hex over ``[[table, revision, [[row_uuid, facts_hash], …]], …]``, in the given order."""
    preimage = canonical_json(
        [[table.name, table.revision, [[row["row_uuid"], row["facts_hash"]] for row in table.rows]] for table in tables]
    )
    return hashlib.sha256(preimage.encode("utf-8")).hexdigest()


#: A row before :func:`_finish`: its cells, and its identity facts by :data:`_IDENTITY_FACTS`.
_Unfinished = tuple[dict[str, str], Mapping[str, IdentityFact]]


def _joined(name: str, row: Mapping[str, str], annotations: Annotations, used: set[Annotation]) -> Annotation | None:
    """The annotation stating *row*'s ``row_uuid`` in table *name*, added to *used*; ``None`` when there is none."""
    found = annotations.by_uuid.get((name, row["row_uuid"]))
    if found is not None:
        used.add(found)
    return found


def _finish(name: str, rows: Sequence[_Unfinished], annotations: Annotations, used: set[Annotation]) -> Table:
    """Hash every row's facts and join the test side's columns to it (:func:`_joined`, :func:`_review`)."""
    revision, columns = REVISIONS[name], _columns(name)
    finished: list[dict[str, str]] = []
    for row, identity_facts in rows:
        kind = row_kind_of(row["row_id"])
        facts = {column: row[column] for column in _FACT_COLUMNS[(name, kind)]}
        row["facts_hash"] = facts_hash(name, revision, row["row_uuid"], facts, identity_facts)
        row.update(_review(_joined(name, row, annotations, used), row["facts_hash"]))
        finished.append({column: row.get(column, "") for column in columns})
    return Table(name=name, revision=revision, rows=tuple(finished))


def _test_cells(annotation: Annotation | None) -> dict[str, str]:
    """The four test-owned cells an annotation is written back as, the pin resolved (:data:`NO_PIN` when none).

    ``accepted`` is written lower-case; a pin on a row whose ``accepted`` is
    empty is ignored and written empty.
    """
    if annotation is None:
        return dict.fromkeys(TEST_COLUMNS, "")
    return {
        "verification_method": annotation.verification_method,
        "comment": annotation.comment,
        "accepted": annotation.accepted,
        "accepted_facts_hash": (annotation.pin or NO_PIN) if annotation.accepted else "",
    }


def _review(annotation: Annotation | None, current: str) -> dict[str, str]:
    """The test-owned cells and the review state of a row whose facts hash is *current*."""
    if annotation is None or not annotation.accepted:
        state = NOT_REVIEWED  # a comment or a method alone accepts nothing
    elif annotation.pin == current:
        state = _ACCEPTED_VALUES[annotation.accepted]
    else:
        state = STALE  # the pinned facts are not the row's, or no facts were pinned
    return {**_test_cells(annotation), REVIEW_STATE: state}


def _disabled_modes(modes: Sequence[DisabledMode]) -> list[dict[str, str]]:
    return [{"port": mode.port, "mode_group_ref": mode.mode_group_ref, "mode_ref": mode.mode_ref} for mode in modes]


def _event_cell(event: TimingEvent | InitEvent | OperationEvent | DataEvent | CallReturnedEvent) -> dict[str, object]:
    """One event as an object of its held fields: an unstated ``name``/``result`` left out, ``period`` as ``period_s``.

    Fields are read by name, never by a dump of the element, so a field the contract adds reaches this table
    only by a change here.
    """
    held: dict[str, object] = {"type": event.type}
    if event.name is not None:
        held["name"] = event.name
    if isinstance(event, TimingEvent):
        held["period_s"] = event.period
        held["disabled_modes"] = _disabled_modes(event.disabled_modes)
    elif isinstance(event, OperationEvent):
        held["port"] = event.port
        held["operation"] = event.operation
    elif isinstance(event, DataEvent):
        held["port"] = event.port
        held["element"] = event.element
        held["disabled_modes"] = _disabled_modes(event.disabled_modes)
    elif isinstance(event, CallReturnedEvent):
        held["port"] = event.port
        held["operation"] = event.operation
        if event.result is not None:
            held["result"] = event.result
    return held


# ---------------------------------------------------------------------------
# What the rows are built from
# ---------------------------------------------------------------------------

#: The resolved identity kinds a row is built for: an occurrence's path, and a type with no occurrence.
_INSTANCE = "instance"
_UNPLACED = "unplaced-type"


@dataclass(frozen=True)
class _Target:
    """What one task entry names: the label its row id uses, and the elements."""

    label: str
    #: The UUIDs of the composition members along the occurrence's path, root first; ``[]`` for a type with no
    #: occurrence, ``None`` for an entry the resolver refuses.
    chain: list[str] | None
    component: str
    type_uuid: str | None
    runnable_uuid: str | None
    #: The key the runnable rows look the entry up by, ``None`` when refused.
    key: tuple[Identity, str] | None

    @property
    def identity(self) -> list[Any]:
        """``[occurrence chain, type uuid, runnable uuid]``, a refused part ``None``."""
        return [self.chain, self.type_uuid, self.runnable_uuid]


@dataclass(frozen=True)
class _Model:
    """The elements the rows are built from, each read once."""

    swcs: dict[str, SWComponent]
    tasks: list[Task]
    identities: SchedulingIdentities
    #: Each declared type's occurrence paths, sorted.
    occurrences: dict[str, list[str]]
    #: Every task entry's target, by ``(task name, position)``.
    targets: dict[tuple[str, int], _Target]
    #: The task each resolved runnable is mapped to, the first task listed winning.
    slots: dict[tuple[Identity, str], Task]
    refs: dict[str, str]
    task_refs: dict[str, str]


def _chain(identities: SchedulingIdentities, path: str) -> list[str]:
    """The UUIDs of the composition members along occurrence *path*, root first."""
    return [member.uuid or "" for member in identities.members_on(path)]


def _first_by_name(elements: Iterable[Any]) -> dict[str, Any]:
    by_name: dict[str, Any] = {}
    for element in elements:
        by_name.setdefault(element.name, element)
    return by_name


def _source_refs(view: ModelView, layer: str, names: Iterable[str]) -> dict[str, str]:
    """Each element's ``source_ref``: the first file declaring it, model-root-relative in ``/`` form, else empty."""
    stored = view.storage_names(layer)
    return {name: (stored.get(name) or [""])[0] for name in names}


def _target(entry: TaskRunnableRef, identities: SchedulingIdentities, swcs: Mapping[str, SWComponent]) -> _Target:
    resolution = identities.resolve(entry.swc, entry.instance)
    kind, value = resolution.identity[0], resolution.identity[-1]
    component = resolution.type or entry.swc or ""
    swc = swcs.get(component)
    runnable = next((item for item in swc.runnables if item.name == entry.runnable), None) if swc else None
    type_uuid, runnable_uuid = (swc.uuid if swc else None), (runnable.uuid if runnable else None)
    if resolution.refusal is not None or kind not in (_INSTANCE, _UNPLACED) or value is None:
        written = written_selector(entry.swc, entry.instance)
        return _Target(written, None, component, type_uuid, runnable_uuid, None)
    key = (resolution.identity, entry.runnable)
    if kind == _UNPLACED:
        label = f"{value} (not in composition)"
        return _Target(label, [], component, type_uuid, runnable_uuid, key)
    return _Target(value, _chain(identities, value), component, type_uuid, runnable_uuid, key)


def _slots(tasks: Sequence[Task], targets: Mapping[tuple[str, int], _Target]) -> dict[tuple[Identity, str], Task]:
    """The task each resolved runnable is mapped to: the first in task listing order."""
    slots: dict[tuple[Identity, str], Task] = {}
    for task in tasks:
        for position in range(1, len(task.runnables) + 1):
            key = targets[(task.name, position)].key
            if key is not None:
                slots.setdefault(key, task)
    return slots


def _read_model(view: ModelView) -> _Model:
    swcs: dict[str, SWComponent] = _first_by_name(view.swcs)
    listed: list[Task] = list(_first_by_name(view.tasks).values())
    identities = identities_for(view)
    occurrences: dict[str, list[str]] = {}
    for path, component in identities.occurrences():
        if component in swcs:
            occurrences.setdefault(component, []).append(path)
    targets = {
        (task.name, position): _target(entry, identities, swcs)
        for task in listed
        for position, entry in enumerate(task.runnables, start=1)
    }
    return _Model(
        swcs=swcs,
        tasks=sorted(listed, key=lambda task: task.name),
        identities=identities,
        occurrences={component: sorted(paths) for component, paths in occurrences.items()},
        targets=targets,
        slots=_slots(listed, targets),
        refs=_source_refs(view, "swc", swcs),
        task_refs=_source_refs(view, "tasks", (task.name for task in listed)),
    )


# ---------------------------------------------------------------------------
# The missing-UUID refusal
# ---------------------------------------------------------------------------

#: How many holders the refusal names before counting the rest.
_NAMED_HOLDERS = 5


def _members_on_paths(model: _Model) -> Iterator[tuple[str, CompositionMember]]:
    """Every composition member on an occurrence path, with the composition declaring it, each once."""
    seen: set[tuple[str, str]] = set()
    for paths in model.occurrences.values():
        for path in paths:
            owner = model.identities.root or ""
            for member in model.identities.members_on(path):
                if (owner, member.name) not in seen:
                    seen.add((owner, member.name))
                    yield owner, member
                owner = member.composition or ""


def _entry_words(entry: TaskRunnableRef) -> str:
    swc, instance, runnable = entry.swc, entry.instance, entry.runnable
    selector = f"swc: {swc}" if swc is not None else f"instance: {instance}"
    return f"{{{selector}, runnable: {runnable}}}"


def _holders_without_uuid(model: _Model) -> list[str]:
    """Every element a row needs that holds no ``uuid``, named ``layer:identity`` and the member, never a path."""
    holders: list[str] = []
    for name, swc in sorted(model.swcs.items()):
        holders += [f"swc:{name}"] if swc.uuid is None else []
        unheld = [item.name for item in swc.runnables if item.uuid is None]
        holders += [f"swc:{name} runnable '{runnable}'" for runnable in unheld]
    members = [(owner, member.name) for owner, member in _members_on_paths(model) if member.uuid is None]
    holders += [f"compositions:{owner} member '{member}'" for owner, member in members]
    for task in model.tasks:
        task_name = task.name
        holders += [f"tasks:{task_name}"] if task.uuid is None else []
        holders += [f"tasks:{task_name} entry {_entry_words(entry)}" for entry in task.runnables if entry.uuid is None]
    return holders


def _refuse_missing_uuids(model: _Model) -> None:
    holders = _holders_without_uuid(model)
    if not holders:
        return
    named = ", ".join(holders[:_NAMED_HOLDERS])
    rest = len(holders) - _NAMED_HOLDERS
    more = f" and {rest} more" if rest > 0 else ""
    verb = "holds" if len(holders) == 1 else "hold"
    raise TablesRefusedError(
        "the test tables need a uuid on every component type, runnable, composition member, task and task entry; "
        f"{len(holders)} {verb} none: {named}{more}. Run swcraft uuid assign."
    )


# ---------------------------------------------------------------------------
# The rows
# ---------------------------------------------------------------------------


def _blank(name: str) -> dict[str, str]:
    return dict.fromkeys(_SWCRAFT_COLUMNS[name], "")


def _component_row(name: str, swc: SWComponent, model: _Model, effective: Mapping[str, str]) -> _Unfinished:
    paths = model.occurrences.get(name, [])
    row = _blank(COMPONENTS) | {
        "row_id": f"component:{name}",
        "row_uuid": swc.uuid or "",
        "kind": swc.type,
        "external": _boolean(swc.external),
        "asil_declared": swc.asil or "",
        "asil_effective": effective[name],
        "memory": canonical_json(swc.memory),
        "satisfies": canonical_json(swc.satisfies),
        "occurrences": _lines(paths),
        "description": swc.description,
        "source_ref": model.refs[name],
    }
    return row, {"occurrences": sorted((_chain(model.identities, path) for path in paths), key=canonical_json)}


def _mapped(name: str, runnable: str, model: _Model) -> tuple[list[str], list[Any]]:
    """A runnable's ``mapped`` lines, one per occurrence, and the ``[chain, task uuid]`` pairs they stand for."""
    paths = model.occurrences.get(name)
    if not paths:
        task = model.slots.get(((_UNPLACED, name), runnable))
        line = _NOT_IN_COMPOSITION + (_ARROW + task.name if task else "")
        return [line], [[[], task.uuid if task else None]]
    lines, pairs = [], []
    for path in paths:
        task = model.slots.get(((_INSTANCE, path), runnable))
        target = task.name if task else "not mapped"
        lines.append(f"{path}{_ARROW}{target}")
        pairs.append([_chain(model.identities, path), task.uuid if task else None])
    return lines, sorted(pairs, key=canonical_json)


def _runnable_row(name: str, swc: SWComponent, runnable: Runnable, model: _Model) -> _Unfinished:
    runnable_name = runnable.name
    lines, pairs = _mapped(name, runnable_name, model)
    row = _blank(COMPONENTS) | {
        "row_id": f"runnable:{name}:{runnable_name}",
        "row_uuid": runnable.uuid or "",
        "symbol": runnable.symbol or "",
        "events": canonical_json([_event_cell(event) for event in runnable.events]),
        "min_start_interval_s": _number(runnable.min_start_interval),
        "concurrent": _boolean(runnable.concurrent),
        "wcet": runnable.wcet or "",
        "wcet_type": runnable.wcet_type or "",
        "mapped": _lines(lines),
        "description": runnable.description,
    }
    identity_facts = {"type": swc.uuid, "effective_symbol": runnable.symbol or runnable.name, "mapped": pairs}
    return row, identity_facts


def _component_rows(model: _Model, effective: Mapping[str, str]) -> list[_Unfinished]:
    """``components.csv``'s rows: each type by name, then its runnables by name."""
    rows: list[_Unfinished] = []
    for name, swc in sorted(model.swcs.items()):
        rows.append(_component_row(name, swc, model, effective))
        rows += [
            _runnable_row(name, swc, runnable, model)
            for runnable in sorted(swc.runnables, key=lambda runnable: runnable.name)
        ]
    return rows


def _task_row(task: Task, model: _Model, hardware: Mapping[str, Hardware]) -> _Unfinished:
    core = core_of(task, hardware)
    task_name = task.name
    row = _blank(SCHEDULING) | {
        "row_id": f"task:{task_name}",
        "row_uuid": task.uuid or "",
        "period_s": _number(task.period),
        "priority": _number(task.priority),
        "partition": task.partition,
        "core": core.name if core is not None else "",
        "wcet": task.wcet or "",
        "description": task.description,
        "source_ref": model.task_refs[task.name],
    }
    return row, {}


def _entry_row(task: Task, position: int, entry: TaskRunnableRef, model: _Model) -> _Unfinished:
    task_name, runnable = task.name, entry.runnable
    target = model.targets[(task_name, position)]
    row = _blank(SCHEDULING) | {
        "row_id": f"entry:{task_name}:{target.label}:{runnable}",
        "row_uuid": entry.uuid or "",
        "position": _number(position),
        "component": target.component,
    }
    return row, {"task": task.uuid, "target": target.identity}


def _scheduling_rows(model: _Model, hardware: Mapping[str, Hardware]) -> list[_Unfinished]:
    """``scheduling.csv``'s rows: each task by name, then its entries in list order."""
    rows: list[_Unfinished] = []
    for task in model.tasks:
        rows.append(_task_row(task, model, hardware))
        rows += [_entry_row(task, position, entry, model) for position, entry in enumerate(task.runnables, start=1)]
    return rows


def _orphan_order(annotation: Annotation) -> tuple[Any, ...]:
    """Known tables in :data:`TABLE_ORDER`, then any other name alphabetically; then row id, UUID and the cells."""
    table = annotation.table
    rank = (0, TABLE_ORDER.index(table), "") if table in TABLE_ORDER else (1, 0, table)
    cells = (annotation.verification_method, annotation.comment, annotation.accepted, annotation.pin or "")
    return (*rank, annotation.row_id, annotation.row_uuid, *cells)


def _orphans(annotations: Annotations, used: set[Annotation]) -> tuple[Mapping[str, str], ...]:
    """The annotations no row joined, and every retained one, in :func:`_orphan_order`."""
    unjoined = [annotation for annotation in annotations.by_uuid.values() if annotation not in used]
    ordered = sorted([*unjoined, *annotations.retained], key=_orphan_order)
    return tuple(
        {"table": annotation.table, "row_id": annotation.row_id, "row_uuid": annotation.row_uuid}
        | _test_cells(annotation)
        for annotation in ordered
    )


def build_test_tables(model_root: ModelInput, project_name: str, annotations: Annotations | None = None) -> TestTables:
    """The two tables over the model *model_root* (a view, or its root), built in memory.

    A missing root raises :class:`~swcraft_tools.model_state.ModelRootNotFoundError`; an element a row needs holding
    no ``uuid`` raises :class:`TablesRefusedError` before any row is built. *project_name* is the manifest's
    ``name``. *annotations*, when given, are joined to the rows by ``row_uuid``; those that join no row, and the
    retained ones, become :attr:`TestTables.orphans`.
    """
    view = as_view(model_root)
    model = _read_model(view)
    _refuse_missing_uuids(model)
    effective = effective_asil_levels(list(model.swcs.values()), view.requirements)
    hardware = hardware_by_name(view.hardware)

    given = annotations if annotations is not None else Annotations()
    used: set[Annotation] = set()
    tables = (
        _finish(COMPONENTS, _component_rows(model, effective), given, used),
        _finish(SCHEDULING, _scheduling_rows(model, hardware), given, used),
    )
    return TestTables(tables=tables, project=project_name, orphans=_orphans(given, used))


# ---------------------------------------------------------------------------
# The CSV text: every field quoted, every record ending in "\n"
# ---------------------------------------------------------------------------


def _csv_text(columns: Sequence[str], rows: Iterable[Mapping[str, str]]) -> str:
    """A header and *rows* as CSV text: ``QUOTE_ALL``, records ended by ``\\n``, a field's own line ends kept.

    ``QUOTE_ALL`` because ``QUOTE_MINIMAL`` with a ``\\n`` terminator leaves a lone ``\\r`` unquoted, which a
    reader takes as a record end. Write the text without newline translation (``newline="\\n"``).
    """
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([row[column] for column in columns])
    return buffer.getvalue()


def table_csv(table: Table) -> str:
    """*table* as its CSV file's text."""
    return _csv_text(table.columns, table.rows)


def orphans_csv(orphans: Iterable[Mapping[str, str]]) -> str:
    """The orphaned annotations as ``orphaned-annotations.csv``'s text (the header alone when there are none)."""
    return _csv_text(ORPHAN_COLUMNS, orphans)


# ---------------------------------------------------------------------------
# The test side's directory: read, never written
# ---------------------------------------------------------------------------

#: The largest field the reader accepts: a C ``long``'s maximum on Windows too
#: (``sys.maxsize`` overflows there). The default 131 072 characters would refuse
#: SWCraft's own export handed back, since a description has no length limit.
FIELD_SIZE_LIMIT = 2**31 - 1

#: The file names the directory may hold, each to its table (the orphan file to ``None``).
_ANNOTATION_FILES: Mapping[str, str | None] = {
    **{f"{name}.csv": name for name in (*TABLE_ORDER, *RETIRED_TABLES)},
    f"{ORPHANS}.csv": None,
}


class AnnotationsError(Exception):
    """An annotations directory or file refused: the message names the file as given, its line and column."""


@dataclass(frozen=True)
class Annotation:
    """The test side's columns of one row, as read: ``accepted`` normalised, the pin resolved.

    *pin* is the facts hash the acceptance refers to (``accepted_facts_hash`` when filled, else the same file's
    ``facts_hash`` when ``accepted`` is set, spaces stripped), or ``None`` when ``accepted`` is empty or no hash
    was found.
    """

    table: str
    row_id: str
    row_uuid: str
    verification_method: str
    comment: str
    accepted: str
    pin: str | None
    file: str
    line: int


@dataclass(frozen=True)
class Annotations:
    """Every annotation read, and the directory's files that name no table.

    *by_uuid* holds those that may join a row, by ``(table, row_uuid)``; *retained* those that never can (a retired
    table's, and an orphan file's with no ``row_uuid``), each kept apart, carried as orphans.
    """

    by_uuid: Mapping[tuple[str, str], Annotation] = field(default_factory=dict)
    retained: tuple[Annotation, ...] = ()
    unknown_files: tuple[str, ...] = ()


def _where(file: str, line: int, column: int | None = None) -> str:
    return f"{file}: line {line}" + (f", column {column}" if column is not None else "")


def _decode(file: str, data: bytes) -> str:
    """*data* as UTF-8 text, a leading byte order mark skipped; a non-UTF-8 byte refused at its line and column."""
    # The mark is stripped before decoding, so the error's offset indexes the same bytes as the count below.
    data = data.removeprefix(b"\xef\xbb\xbf")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        before = data[: error.start]
        line = before.count(b"\n") + 1
        column = error.start - (before.rfind(b"\n") + 1) + 1
        raise AnnotationsError(f"{_where(file, line, column)}: the file is not UTF-8 text") from None


def _records(file: str, text: str) -> Iterator[tuple[int, list[str]]]:
    """Each CSV record of *text* with the line it starts on (``\\r\\n`` and ``\\n`` records alike).

    The whole text is parsed under :data:`FIELD_SIZE_LIMIT` before the first record is returned, and Python's
    process-wide ``csv.field_size_limit`` is put back, whether the parse ends or raises.
    """
    found: list[tuple[int, list[str]]] = []
    previous = csv.field_size_limit(FIELD_SIZE_LIMIT)
    try:
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        start = 1
        try:
            for record in reader:
                found.append((start, record))
                start = reader.line_num + 1
        except csv.Error as error:
            raise AnnotationsError(f"{_where(file, start)}: not a readable CSV record ({error})") from None
    finally:
        csv.field_size_limit(previous)
    return iter(found)


def _key(annotation: Annotation) -> tuple[str, str, str] | None:
    """What one annotation is told apart by: its ``row_uuid``, else its ``row_id``; ``None`` when it states neither."""
    if annotation.row_uuid:
        return (annotation.table, "row_uuid", annotation.row_uuid)
    if annotation.row_id:
        return (annotation.table, "row_id", annotation.row_id)
    return None


def _same_carried(first: Annotation, second: Annotation) -> bool:
    """Whether two annotations of a retired table are one: the same ``row_id`` and the same cells as carried.

    A retired table's file left beside the orphan file that carries its annotations states each of them twice.
    """
    return first.table in RETIRED_TABLES and (first.row_id, _test_cells(first)) == (second.row_id, _test_cells(second))


def _header(file: str, records: Iterator[tuple[int, list[str]]], table: str | None) -> tuple[int, dict[str, int]]:
    """The header's line and its column indexes by name; a repeated name or a missing required column refused."""
    header_line, header = next(records, (1, []))
    columns: dict[str, int] = {}
    for index, name in enumerate(column.strip() for column in header):
        if name and name in columns:
            raise AnnotationsError(
                f"{_where(file, header_line, index + 1)}: the header names the column '{name}' twice"
                f" (first in column {columns[name] + 1})"
            )
        if name:
            columns[name] = index
    required = ("table",) if table is None else ("row_uuid",) if table in TABLE_ORDER else ()
    for name in required:
        if name not in columns:
            raise AnnotationsError(f"{_where(file, header_line)}: the header has no '{name}' column")
    return header_line, columns


class _FileReader:
    """One annotations file's rows, read by its header's column names."""

    def __init__(self, file: str, columns: Mapping[str, int], table: str | None) -> None:
        self.file, self.columns, self.table = file, columns, table

    def cell(self, record: list[str], name: str) -> str:
        index = self.columns.get(name)
        return record[index] if index is not None and index < len(record) else ""

    def at(self, line: int, name: str) -> str:
        return _where(self.file, line, self.columns[name] + 1)

    def row_table(self, line: int, record: list[str]) -> str:
        if self.table is not None:
            return self.table
        named = self.cell(record, "table").strip()
        if named not in (*TABLE_ORDER, *RETIRED_TABLES):
            known = ", ".join((*TABLE_ORDER, *RETIRED_TABLES))
            raise AnnotationsError(f"{self.at(line, 'table')}: '{named}' names no table (one of {known})")
        return named

    def annotation(self, line: int, record: list[str]) -> Annotation | None:
        """The row's annotation, or ``None`` for a row with every test-owned cell empty."""
        if not any(value.strip() for value in record):
            return None  # a spreadsheet's trailing empty row
        table = self.row_table(line, record)
        if not any(self.cell(record, name).strip() for name in TEST_COLUMNS):
            return None  # four empty test-owned cells: a generated row nobody annotated, not an annotation
        row_uuid = self.cell(record, "row_uuid")  # verbatim: a model UUID may hold spaces (element_identity.Uuid)
        if not row_uuid and self.table in TABLE_ORDER:
            raise AnnotationsError(f"{self.at(line, 'row_uuid')}: the row has no row_uuid")
        accepted = self.cell(record, "accepted").strip().lower()
        if accepted and accepted not in _ACCEPTED_VALUES:
            raise AnnotationsError(
                f"{self.at(line, 'accepted')}: accepted is '{self.cell(record, 'accepted')}'; write yes, no or leave"
                " it empty"
            )
        pinned = self.cell(record, "accepted_facts_hash").strip() or self.cell(record, "facts_hash").strip()
        return Annotation(
            table=table,
            row_id=self.cell(record, "row_id").strip(),
            row_uuid=row_uuid,
            verification_method=self.cell(record, "verification_method"),
            comment=self.cell(record, "comment"),
            accepted=accepted,
            pin=(pinned or None) if accepted else None,
            file=self.file,
            line=line,
        )


def _read_file(file: str, data: bytes, table: str | None) -> tuple[_FileReader, list[Annotation]]:
    """The annotations of one file: a table's (*table*, current or retired) or the orphan file's (``None``)."""
    records = _records(file, _decode(file, data))
    _, columns = _header(file, records, table)
    reader = _FileReader(file, columns, table)
    found = [annotation for line, record in records if (annotation := reader.annotation(line, record)) is not None]
    return reader, found


def _admit(
    keyed: dict[tuple[str, str, str], Annotation], reader: _FileReader, annotations: Sequence[Annotation]
) -> list[Annotation]:
    """One file's unkeyed *annotations*; its keyed ones are added to *keyed*.

    Refused: a key repeated within the file, and one an earlier file holds, unless :func:`_same_carried`.
    """
    unkeyed: list[Annotation] = []
    lines: dict[tuple[str, str, str], int] = {}
    for annotation in annotations:
        key = _key(annotation)
        if key is None:
            unkeyed.append(annotation)
            continue
        if key in lines:
            raise AnnotationsError(
                f"{reader.at(annotation.line, key[1])}: the {key[1]} '{key[2]}' is repeated"
                f" (first on line {lines[key]})"
            )
        lines[key] = annotation.line
        first = keyed.get(key)
        if first is None:
            keyed[key] = annotation
        elif not _same_carried(first, annotation):
            raise AnnotationsError(
                f"{_where(annotation.file, annotation.line)}: the {key[1]} '{key[2]}' of"
                f" {annotation.table} is annotated twice (also {_where(first.file, first.line)})"
            )
    return unkeyed


def _joinable(annotation: Annotation) -> bool:
    """Whether *annotation* may join a row: a current table's, stating a ``row_uuid``."""
    return annotation.table in TABLE_ORDER and bool(annotation.row_uuid)


def read_annotations(directory: str | os.PathLike[str]) -> Annotations:
    """The test side's annotations under *directory*: read, never written.

    Each table file (``components.csv``, ``scheduling.csv``, the retired ``component-placement.csv`` and
    ``runnable-scheduling.csv``) and ``orphaned-annotations.csv`` the directory holds is read as UTF-8 (a byte order
    mark skipped), its columns by header name; every column but ``table``, ``row_id``, ``row_uuid``, the four test
    columns and ``facts_hash`` is ignored. Lenient where a spreadsheet differs harmlessly: ``\\r\\n`` records,
    spaces around ``row_id``, ``accepted`` and the hashes, ``Yes`` for ``yes``, empty rows. ``row_uuid`` is read
    verbatim, spaces included: the model's ``uuid`` admits them, so a trimmed cell would be another UUID. A row whose
    four test-owned cells are all empty is no annotation. A current table's annotation and an orphan stating a
    ``row_uuid`` go to :attr:`Annotations.by_uuid`; a retired table's and a UUID-less orphan to
    :attr:`Annotations.retained`.

    Refused with :class:`AnnotationsError`, naming the file as *directory* gives it, line and column: a missing
    directory; a current table's file without ``row_uuid`` or a row of it filling a test cell with ``row_uuid``
    empty; an orphan file without ``table`` or naming no known table; a header naming a column twice; one key
    (``row_uuid``, else ``row_id``) twice in a table, within a file or across files, except a retired table's
    stated in two files with the same ``row_id`` and test cells (its old file kept beside the orphan file carrying
    it), read once; an ``accepted`` other than ``yes``/``no``/empty; a file that is not UTF-8. ``manifest.json`` is
    expected and not read; every other entry is listed in :attr:`Annotations.unknown_files`. What it does not
    reach: where the directory lies (:func:`annotations_location_refusal`'s); a pin that is no hash (the row is
    ``stale``).
    """
    root = Path(directory)
    if not root.is_dir():
        raise AnnotationsError(f"{os.fspath(directory)}: the annotations directory does not exist")
    keyed: dict[tuple[str, str, str], Annotation] = {}
    unkeyed: list[Annotation] = []
    unknown: list[str] = []
    for entry in sorted(root.iterdir(), key=lambda path: path.name):
        if entry.name not in _ANNOTATION_FILES:
            if entry.name != MANIFEST_FILE:  # a handed-back bundle's own manifest: expected, not read
                unknown.append(entry.name)
            continue
        file = os.path.join(os.fspath(directory), entry.name)
        try:
            data = entry.read_bytes()
        except OSError as error:
            raise AnnotationsError(f"{file}: the file cannot be read ({error.strerror or error})") from None
        unkeyed.extend(_admit(keyed, *_read_file(file, data, _ANNOTATION_FILES[entry.name])))
    return Annotations(
        by_uuid={(found.table, found.row_uuid): found for found in keyed.values() if _joinable(found)},
        retained=tuple(found for found in (*keyed.values(), *unkeyed) if not _joinable(found)),
        unknown_files=tuple(unknown),
    )


def annotations_location_refusal(directory: Path, *, output_directory: Path, roots: Mapping[str, Path]) -> str | None:
    """Why the annotations *directory* may not be used where it lies, or ``None``.

    Every path is resolved first, so a link is judged by where it points. The directory may not equal, contain or
    lie inside *output_directory* (the bundle would be written over the test side's files), nor equal or lie
    inside any of *roots*, given by the name the refusal states: ``model_root`` (it would sit among the model's
    layers), ``dist_root`` and ``views_root`` (``clean-outputs`` removes them). **Compared case-insensitively**
    on every platform, failing closed: a pair distinct on a case-sensitive filesystem is refused too. What it
    does not reach: a filesystem that folds case otherwise than ``str.casefold`` does, and two spellings of one
    place only a filesystem probe would equate (a hard link or a bind mount).
    """
    resolved = resolved_path(directory)
    if paths_overlap(resolved, resolved_path(output_directory)):
        return "the annotations directory overlaps the test tables' output directory"
    for name, root in roots.items():
        if path_contains(resolved_path(root).casefold(), resolved.casefold()):
            return f"the annotations directory lies inside {name}"
    return None


# ---------------------------------------------------------------------------
# The bundle and the command's run
# ---------------------------------------------------------------------------

#: What an empty cell and an empty collection mean, stated once in ``manifest.json``.
EMPTY_CELL = (
    "An empty cell of a column of the row's kind means 'not declared in the model' and nothing else; a column of "
    "the other row kind is empty; a collection is always written, [] or {} when it declares no member; what is "
    "unmapped is said in words, never by an empty cell."
)

#: Each row kind's row-id rule, in words, for ``manifest.json``.
_ROW_ID_RULES: Mapping[str, str] = {
    _COMPONENT: "component:<Type>, one group row per component type",
    _RUNNABLE: "runnable:<Type>:<Runnable>, one row per runnable of the type, after its group row",
    _TASK: "task:<Task>, one group row per task",
    _ENTRY: (
        "entry:<Task>:<occurrence>:<Runnable>, one row per entry of the task in list order, after its group row; "
        "<occurrence> is the occurrence path, or '<Type> (not in composition)' for a type with no occurrence"
    ),
}

#: Each row kind's ``row_uuid`` rule, in words, for ``manifest.json``.
_ROW_UUID_RULES: Mapping[str, str] = {
    _COMPONENT: "the component type's uuid",
    _RUNNABLE: "the runnable's uuid",
    _TASK: "the task's uuid",
    _ENTRY: "the task entry's own uuid",
}

#: What each column means, units included, for ``manifest.json``: the meaning both tables share.
_MEANINGS: Mapping[str, str] = {
    "row_id": (
        "The row's stable name: names only, never a period, partition, core, file or comment (not a fact); the "
        "part before the first ':' is the row's kind."
    ),
    "row_uuid": (
        "The uuid of the one model element the row stands for, as the model holds it; the test side's annotations "
        "join the row by it (not a fact; the row is hashed under it)."
    ),
    "kind": "The component type's kind: application, service or ecu_abstraction.",
    "external": "Whether the component is declared external: true or false.",
    "asil_declared": "The safety level the component declares; empty when it declares none.",
    "asil_effective": (
        "The effective safety level: the declared one, else the highest level of the requirements allocated to "
        "the component; QM when nothing is allocated."
    ),
    "memory": "The component's declared memory map, memory name to bytes, as a JSON object.",
    "satisfies": "The requirement links the component declares, as written, as a JSON list.",
    "occurrences": (
        "The type's occurrences the root composition reaches, one path per line (member names joined by /); empty "
        "when it has none (names: hashed by the members' uuids)."
    ),
    "symbol": "The runnable's declared entry-point symbol; empty when none is declared (the symbol is then the name).",
    "events": "The runnable's events, each an object of its declared fields (periods as period_s, in seconds).",
    "min_start_interval_s": "The runnable's minimum start interval in seconds.",
    "concurrent": "Whether the runnable may run concurrently with itself: true or false.",
    "wcet_type": "Whether the budget is gross or net, as declared; empty when no budget is declared.",
    "mapped": (
        "One line per occurrence of the type: '<path> → <task>' or '<path> → not mapped'; for a type with no "
        "occurrence 'not-in-composition', or 'not-in-composition → <task>' when an swc entry maps it (names: "
        "hashed by the members' and the task's uuids)."
    ),
    "period_s": "The task's period in seconds.",
    "priority": "The task's priority.",
    "partition": "The task's partition.",
    "core": "The core the task's partition is placed on; empty when none is declared.",
    "position": "The entry's 1-based place in the task's list, the declared order: never an execution order.",
    "facts_hash": (
        "The first 16 hex digits of sha256 over the row's table, revision, row_uuid, the fact columns of its kind "
        "and its identity facts (what its names stand for, by uuid): a rename moves no hash, except a runnable row's "
        "when it declares no symbol, whose entry point is its name."
    ),
    "verification_method": "The test side's: how the row is verified. SWCraft carries it, never writes it.",
    "comment": "The test side's comment. SWCraft carries it, never writes it.",
    "accepted": "The test side's verdict: yes, no or empty. A comment or a method alone accepts nothing.",
    "accepted_facts_hash": (
        "The facts_hash the verdict refers to; none when no facts could be found. Clear it to accept the current facts."
    ),
    "review_state": (
        "Computed by SWCraft: not-reviewed, accepted, rejected, or stale when the verdict refers to other facts."
    ),
    "table": "The table the orphaned annotation was written for; a retired table's name is kept.",
}

#: The meanings that differ between the two tables.
_TABLE_MEANINGS: Mapping[str, Mapping[str, str]] = {
    COMPONENTS: {
        "wcet": "The runnable's execution-time budget as written (for example 400us): a budget, not a measurement.",
        "description": "The type's or the runnable's description as written in the model.",
        "source_ref": "The file declaring the component type, relative to model_root (not a fact; not hashed).",
    },
    SCHEDULING: {
        "wcet": "The task's execution-time budget as written (for example 1200us): a budget, not a measurement.",
        "component": (
            "The component type of the occurrence the entry resolves to: the one name row_id does not hold (not a "
            "fact; hashed by its uuid)."
        ),
        "description": "The task's description as written in the model.",
        "source_ref": "The file declaring the task, relative to model_root (not a fact; not hashed).",
    },
}

#: The review states in the order the printed counts and the manifest give them.
_STATE_ORDER = (ACCEPTED, STALE, REJECTED, NOT_REVIEWED)


def _meaning(table: str | None, column: str) -> str:
    return (_TABLE_MEANINGS.get(table or "") or {}).get(column) or _MEANINGS[column]


def _column_entries(table: str | None, columns: Sequence[str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for column in columns:
        entry: dict[str, Any] = {"name": column, "owner": "test" if column in TEST_COLUMNS else "swcraft"}
        if table is not None:
            owned = column in _SWCRAFT_COLUMNS[table]
            entry["row_kinds"] = list(_column_kinds(table, column) if owned else ROW_KINDS[table])
        entry["meaning"] = _meaning(table, column)
        entries.append(entry)
    return entries


def review_counts(table: Table) -> dict[str, int]:
    """How many rows of *table* are in each review state, in the printed order."""
    counts = dict.fromkeys(_STATE_ORDER, 0)
    for row in table.rows:
        counts[row[REVIEW_STATE]] += 1
    return counts


def _row_kind_entries(table: Table) -> list[dict[str, Any]]:
    return [
        {
            "row_kind": kind,
            "rows": sum(1 for row in table.rows if row_kind_of(row["row_id"]) == kind),
            "row_id": _ROW_ID_RULES[kind],
            "row_uuid": _ROW_UUID_RULES[kind],
            "fact_columns": list(_FACT_COLUMNS[(table.name, kind)]),
            "identity_facts": list(_IDENTITY_FACTS[kind]),
        }
        for kind in ROW_KINDS[table.name]
    ]


def manifest_json(tables: TestTables) -> str:
    """``manifest.json``'s text: versions, the project, the facts digest and every table's row kinds and columns.

    No timestamp, no host path and no annotations path: the same model and the same annotations give the same
    bytes.
    """
    document = {
        "schema_version": SCHEMA_VERSION,
        "swcraft_version": __version__,
        "contract_version": current_registry().contract_version,
        "project": tables.project,
        "facts_digest": facts_digest(tables.tables),
        "empty_cell": EMPTY_CELL,
        "tables": [
            {
                "file": table.file,
                "revision": table.revision,
                "rows": len(table.rows),
                "row_kinds": _row_kind_entries(table),
                "review_states": review_counts(table),
                "columns": _column_entries(table.name, table.columns),
            }
            for table in tables.tables
        ],
        "orphaned_annotations": {
            "file": f"{ORPHANS}.csv",
            "rows": len(tables.orphans),
            "columns": _column_entries(None, ORPHAN_COLUMNS),
        },
    }
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def bundle_files(tables: TestTables) -> list[tuple[str, str]]:
    """The bundle's four ``(file name, text)`` pairs: the manifest, the two tables, the orphan file."""
    return [
        (MANIFEST_FILE, manifest_json(tables)),
        *((table.file, table_csv(table)) for table in tables.tables),
        (f"{ORPHANS}.csv", orphans_csv(tables.orphans)),
    ]


class TablesRefusedError(Exception):
    """The run is refused before anything is written; the message is the one ``Error:`` sentence."""


class TablesPartlyReplacedError(Exception):
    """A rename failed after an earlier file of the bundle had been replaced: the bundle is mixed."""


@dataclass(frozen=True)
class GeneratedTestTables:
    """What a run wrote: the directory, the tables, and what the annotations directory held besides them."""

    directory: Path
    tables: TestTables
    annotations_read: bool
    unknown_files: tuple[str, ...] = ()
    #: The retired tables' files left in the output directory because removing them failed.
    retired_kept: tuple[str, ...] = ()


def _write_bundle(directory: Path, files: Sequence[tuple[str, str]]) -> tuple[str, ...]:
    """The retired tables' files that could not be removed once *files* are written through ``write_report_files``.

    A failed write is a partly replaced bundle exactly when a file was renamed into place before it, counted, never
    inferred from the files on disk. Raises ``OSError`` when nothing was replaced,
    :class:`TablesPartlyReplacedError` otherwise; a retired file that cannot be removed leaves the bundle whole.
    """
    replaced: list[Path] = []
    try:
        write_report_files(directory, [(directory / name, text) for name, text in files], after_replace=replaced.append)
    except OSError as error:
        if replaced:
            raise TablesPartlyReplacedError(error.strerror or str(error)) from error
        raise
    # A retired table's file left by an earlier format would be handed back beside the orphan file that now
    # carries its annotations.
    kept: list[str] = []
    for retired in RETIRED_TABLES:
        try:
            (directory / f"{retired}.csv").unlink(missing_ok=True)
        except OSError:
            kept.append(f"{retired}.csv")
    return tuple(kept)


def generate_test_tables(
    project: SwcraftProject,
    annotations_dir: str | None = None,
    *,
    manifest_records: Sequence[ConsistencyIssue] = (),
) -> GeneratedTestTables:
    """``swcraft generate test-tables``: refuse, read, build in memory, then write the bundle.

    In order: the output directory ``<dist_root>/test-tables`` must resolve below the resolved ``dist_root`` (a
    link taking it elsewhere is refused); the model is checked as ``check-model`` checks it, with
    *manifest_records* (the manifest's own findings) placed first, and an error finding refuses, a warning
    nothing; the annotations directory, when given, is placed (:func:`annotations_location_refusal`) and only
    then read (:func:`read_annotations`); the tables are built, refused when an element a row needs holds no
    ``uuid``, the four files written, and a retired table's file left in the directory removed (one that cannot be
    is named in :attr:`GeneratedTestTables.retired_kept`). Every refusal
    is a :class:`TablesRefusedError` (or an :class:`AnnotationsError`) raised before anything is written.

    What it does not reach: a failure before the first rename replaces nothing and may leave the directory it
    created, empty; a rename refused after another file was renamed leaves a mixed bundle, raised as
    :class:`TablesPartlyReplacedError`; a link created between the check and the write; two concurrent runs.
    """
    dist = resolved_path(Path(project.resolved_dist_root))
    try:
        directory = experiment_default_directory(project, REPORT_DIRECTORY)
    except ValueError as error:
        raise TablesRefusedError(str(error)) from None
    if not path_contains(dist, str(directory)):
        raise TablesRefusedError(f"the report directory '<dist_root>/{REPORT_DIRECTORY}' resolves outside 'dist_root'")

    # Judged at the manifest's version, so the tables refuse exactly the model check-model refuses; the gate and
    # the tables share one view, so each layer is read once.
    view = as_view(project.resolved_model_root)
    result = with_records(
        check_cross_layer_consistency(view, project.resolved_arxml_version),
        list(manifest_records),
    )
    if result.issues:
        count = len(result.issues)
        raise TablesRefusedError(
            f"the model is refused: check-model reports {count} error{'' if count == 1 else 's'} "
            "(run swcraft check-model to see them), and the test tables are generated only from a model the gate "
            "passes"
        )

    annotations: Annotations | None = None
    if annotations_dir is not None:
        refusal = annotations_location_refusal(
            Path(annotations_dir),
            output_directory=directory,
            roots={
                "model_root": Path(project.resolved_model_root),
                "dist_root": Path(dist),
                "views_root": Path(project.resolved_views_root),
            },
        )
        if refusal is not None:
            raise TablesRefusedError(f"{annotations_dir}: {refusal}")
        annotations = read_annotations(annotations_dir)

    tables = build_test_tables(view, project.name, annotations)
    kept = _write_bundle(directory, bundle_files(tables))
    return GeneratedTestTables(
        directory=directory,
        tables=tables,
        annotations_read=annotations is not None,
        unknown_files=annotations.unknown_files if annotations is not None else (),
        retired_kept=kept,
    )
