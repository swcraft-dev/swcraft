"""The UUIDs ``import model`` writes: the source's kept, a replaced model's carried, every other one minted.

The mappers copy each element's and member's source ``UUID`` into the model (``None`` where the source states
none). :func:`settle_uuids` then decides, over every element the import writes, in one pass before anything is
written:

0. under a :attr:`WrittenElement.counterpart`, a node stating its counterpart's value keeps it, reserved before any
   other value is judged: what the import writes over keeps the target's identity;
1. a source UUID is kept by its first holder; a later holder of the same UUID in any spelling
   (``element_identity.uuid_identity``), or a holder of a value an element the import leaves in place holds or 0.
   reserved, does not keep it, one line naming both (its only line), and takes one by 2. or 3.;
2. on ``--force``, an element or member that states none takes the UUID its counterpart of the same layer,
   element identity and member path held in the model it replaces (:func:`existing_uuids`), unless another holder
   has it already, which is one line; under a :attr:`WrittenElement.counterpart` the counterpart's, and where the
   counterpart states none, none, unless 1. did not keep its source value;
3. every other element or member gets ``element_identity.mint_uuid()``.

**The order** is the source's: each holder is judged at its own source path (:func:`_source_paths`), its
element's and the ``SHORT-NAME``s it is written with below it (``validator.written_member_paths``); carries and
mints follow the elements' source paths (none: last, in write order), an element before its members. An external
component stub and its ports are holders like any other; declared nowhere in the source, they come last.
**Not reached:** equal members of one element are paired with the replaced model's by occurrence; a holder written
under another name than its source's is placed by :func:`_source_paths`' looser stages, so two such holders of one
value may be judged in walk order; a replaced model's layer that does not load carries nothing, one line.

:func:`uncarried_uuid_entries` reports, per source path and never by the string, every path of a tag the reader
reads into a record (``arxml_reader.UUID_CARRYING_TAGS``) whose UUID no written node kept: family F13. A path a
line of 1. names (:attr:`UuidSettlement.reported`) is passed as kept, and so is a collapsed duplicate stating its
survivor's kept value (:func:`collapsed_onto_kept`); a generated form's value is a loss whatever another keeps.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from swcraft_tools import element_identity
from swcraft_tools.arxml_reader import SkipEntry, SkipLog, report_uncarried_uuid
from swcraft_tools.diagnostics import FIELD, MEMBER, SubjectStep
from swcraft_tools.element_identity import UUID_FIELD
from swcraft_tools.model_registry import ModelRegistry, element_identity_of
from swcraft_tools.model_state import ElementParseError, load_layer_with_placement
from swcraft_tools.validator import UuidNode, element_uuid_nodes, written_member_paths

#: ``(layer, element identity, placement items)``: the file an element is written to.
_ElementKey = tuple[str, str, tuple[tuple[str, str], ...]]


@dataclass(frozen=True)
class WrittenElement:
    """One element the import writes: its layer, its placement, the model object and its source path.

    ``counterpart`` is the element of the model it is written over, where the import keeps that element's
    identity (``import component``): a node with a counterpart node that states none is not minted for, unless
    its source value was not kept.
    """

    layer: str
    element: BaseModel
    placement: Mapping[str, str] = field(default_factory=dict)
    source: str | None = None
    counterpart: BaseModel | None = None


@dataclass(frozen=True)
class ExistingUuids:
    """The UUIDs of the model an import writes over, read before anything is written.

    ``carried`` maps a replaced element's key to its members' UUIDs by member path, each a list of occurrences in
    walk order (``None`` where one states none); ``retained`` maps each UUID an element the import leaves in place
    holds to the words naming its holder; ``lines`` names each layer whose UUIDs could not be read.
    """

    carried: Mapping[_ElementKey, Mapping[str, list[str | None]]] = field(default_factory=dict)
    retained: Mapping[str, str] = field(default_factory=dict)
    lines: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class UuidSettlement:
    """What :func:`settle_uuids` decided.

    ``lines``: one per UUID not taken, a fresh one given in its place, and one per layer whose UUIDs were not read;
    ``kept``: the source paths whose UUID a written node keeps; ``reported``: those whose UUID a line names as not
    kept.
    """

    lines: list[str]
    kept: frozenset[str]
    reported: frozenset[str] = frozenset()


@dataclass
class _Holder:
    """One node the import writes; ``over_target``: a :attr:`WrittenElement.counterpart` holds its occurrence.

    ``element_path`` is its element's source path and ``relative`` the ``SHORT-NAME``s from the element down to the
    node as it is written (``()`` for the element, ``None``: none to tell): together they spell its own path.
    """

    words: str
    node: BaseModel
    carried: str | None
    over_target: bool = False
    element_path: str | None = None
    relative: tuple[str, ...] | None = None

    def keeps_target(self) -> bool:
        """Say whether the node states the value its counterpart holds: the target's identity, written over."""
        return self.over_target and self.carried is not None and _uuid_of(self.node) == self.carried


def _key(layer: str, identity: str, placement: Mapping[str, str]) -> _ElementKey:
    return (layer, identity, tuple(sorted(placement.items())))


def _member_path(steps: tuple[SubjectStep, ...]) -> str:
    return json.dumps([step.to_json() for step in steps], sort_keys=True, default=str)


def _by_member(nodes: Iterable[UuidNode]) -> dict[str, list[BaseModel]]:
    """Group *nodes* by member path, each a list of occurrences in walk order."""
    by_member: dict[str, list[BaseModel]] = {}
    for steps, _words, node in nodes:
        by_member.setdefault(_member_path(steps), []).append(node)
    return by_member


def _by_occurrence(
    nodes: Iterable[UuidNode], counterparts: Mapping[str, Sequence[Any]]
) -> Iterator[tuple[UuidNode, Any, bool]]:
    """Yield each of *nodes* with the counterpart of its member path and occurrence, ``None`` where it has none.

    The flag says whether a counterpart occurrence exists, so a counterpart stating ``None`` is told from none.
    """
    occurrence: Counter[str] = Counter()
    for node in nodes:
        path = _member_path(node[0])
        index = occurrence[path]
        occurrence[path] += 1
        held = counterparts.get(path, ())
        yield node, (held[index] if index < len(held) else None), index < len(held)


def existing_uuids(model_root: Path, written: Sequence[WrittenElement], registry: ModelRegistry) -> ExistingUuids:
    """Read the UUIDs of the model at *model_root* that the elements of *written* replace or leave in place.

    An element is replaced where *written* holds one of its layer, identity and placement, the file the import
    writes over. A layer that does not load carries nothing and reserves nothing, and is named by one line.
    """
    replaced = set()
    for item in written:
        walked = element_uuid_nodes(item.layer, item.element, registry)
        if walked is not None:
            replaced.add(_key(item.layer, walked[0], item.placement))
    carried: dict[_ElementKey, dict[str, list[str | None]]] = {}
    left: list[tuple[str, BaseModel]] = []
    lines: list[str] = []
    for layer in registry.layers_declaring(UUID_FIELD):
        try:
            _present, pairs = load_layer_with_placement(model_root, layer, registry)
        except ElementParseError as error:
            lines.append(unread_layer_line(layer, error))
            continue
        for element, placement in pairs:
            key = _key(layer, element_identity_of(layer, element, registry), placement)
            if key in replaced:
                carried[key] = _member_uuids(layer, element, registry)
            else:
                left.append((layer, element))
    return ExistingUuids(carried, holders_by_uuid(left, registry), lines)


def unread_layer_line(layer: str, error: ElementParseError) -> str:
    """Return the report line of a *layer* whose UUIDs an import could not read, *error* saying why."""
    return (
        f"UUIDs of layer `{layer}` not read ({error}): none of them is carried, and no UUID given is checked "
        "against them"
    )


def _uuid_of(node: Any) -> str | None:
    """Return the ``uuid`` *node* states; every kind declaring the field holds it under that attribute."""
    return node.uuid


def _holders(
    written: Sequence[WrittenElement], rank: Mapping[str, int], existing: ExistingUuids, registry: ModelRegistry
) -> list[_Holder]:
    last = len(rank)
    ordered = sorted(written, key=lambda item: rank.get(item.source, last) if item.source is not None else last)
    holders: list[_Holder] = []
    seen: set[int] = set()
    for item in ordered:
        walked = element_uuid_nodes(item.layer, item.element, registry)
        if walked is None:
            continue
        identity, nodes = walked
        paths = {id(member): path for member, path in written_member_paths(item.element)}
        previous: Mapping[str, list[str | None]]
        if item.counterpart is not None:
            previous = _member_uuids(item.layer, item.counterpart, registry)
        else:
            previous = existing.carried.get(_key(item.layer, identity, item.placement), {})
        for (steps, words, node), carried, counterpart in _by_occurrence(nodes, previous):
            # One object reached twice is one holder.
            if id(node) in seen:
                continue
            seen.add(id(node))
            over_target = item.counterpart is not None and counterpart
            relative = paths.get(id(node), _named_steps(steps))
            holders.append(_Holder(words, node, carried, over_target, item.source, relative))
    return holders


def _named_steps(steps: tuple[SubjectStep, ...]) -> tuple[str, ...] | None:
    """Return the member names *steps* pass through, the node's path below its element; ``None`` where one has none."""
    names: list[str] = []
    for step in steps:
        if step.kind == FIELD:
            continue
        if step.kind != MEMBER or not isinstance(step.value, str):
            return None
        names.append(step.value)
    return tuple(names)


#: The stages :func:`_source_paths` places a holder in, the exact one first.
_STAGES = ("own", "named", "member", "any")


def _source_paths(holders: Sequence[_Holder], sources: Mapping[str, str]) -> dict[int, str]:
    """Return the source path each of *holders* stating a value of *sources* came from, by holder index.

    A holder is placed at its own path (its element's source path and the names it is written with below it)
    first, every holder at that stage before the next; then at a path under its element ending in its written
    name, then at any path under its element, then at any path left stating its value. Each path is placed once.
    """
    by_value: dict[str, list[str]] = {}
    for path, value in sources.items():
        by_value.setdefault(value, []).append(path)
    found: dict[int, str] = {}
    taken: set[str] = set()
    for stage in _STAGES:
        for index, holder in enumerate(holders):
            stated = _uuid_of(holder.node)
            if index in found or stated is None:
                continue
            for path in by_value.get(stated, ()):
                if path not in taken and _found_at(holder, path, stage):
                    found[index] = path
                    taken.add(path)
                    break
    return found


def _found_at(holder: _Holder, path: str, stage: str) -> bool:
    """Say whether *path* is *holder*'s source path at one *stage* of :func:`_source_paths`' search."""
    if stage == "any":
        return True
    if holder.element_path is None or holder.relative is None:
        return False
    if stage == "own":
        return path == "/".join((holder.element_path, *holder.relative))
    within = bool(holder.relative) and path.startswith(f"{holder.element_path}/")
    if stage == "named":
        return within and path.endswith(f"/{holder.relative[-1]}")
    return within


def _in_document_order(holders: Sequence[_Holder], rank: Mapping[str, int], found: Mapping[int, str]) -> list[int]:
    """Return the indices of *holders* in the document order of their source paths, *found* by holder index.

    A holder placed nowhere sorts at its element's path, and one with none last; ties keep walk order.
    """
    last = len(rank)

    def position(index: int) -> tuple[int, int]:
        path = found.get(index, holders[index].element_path)
        return (rank.get(path, last) if path is not None else last, index)

    return sorted(range(len(holders)), key=position)


def _member_uuids(layer: str, element: BaseModel, registry: ModelRegistry) -> dict[str, list[str | None]]:
    """Return *element*'s UUIDs by member path, each a list of occurrences in walk order, ``None`` for none stated."""
    walked = element_uuid_nodes(layer, element, registry)
    by_member = _by_member(walked[1] if walked is not None else ())
    return {path: [_uuid_of(node) for node in nodes] for path, nodes in by_member.items()}


def settle_uuids(
    written: Sequence[WrittenElement],
    registry: ModelRegistry,
    *,
    rank: Mapping[str, int] | None = None,
    sources: Mapping[str, str] | None = None,
    existing: ExistingUuids | None = None,
) -> UuidSettlement:
    """Give every element and member of *written* one UUID no other holder has, in place; return the lines.

    *rank* is each source path's document position (none: write order); *sources* the source's UUIDs by source
    path, which place each holder at its own path; *existing* is what the import writes over,
    :func:`existing_uuids`' answer on ``--force``.
    """
    existing = existing if existing is not None else ExistingUuids()
    holders = _holders(written, rank or {}, existing, registry)
    found = _source_paths(holders, sources or {})
    # Keyed by ``uuid_identity``: two spellings of one UUID are one claim, as ``rule:identity.duplicate-uuid`` reads.
    claimed: dict[str, str] = {_claim_key(value): words for value, words in existing.retained.items()}
    lines: list[str] = list(existing.lines)
    kept: set[str] = {found[index] for index, holder in enumerate(holders) if holder.keeps_target() and index in found}
    reported: set[str] = set()
    # The target's identity on what the import writes over is reserved before any imported value is judged.
    for holder in holders:
        if holder.keeps_target():
            claimed.setdefault(_claim_key(str(holder.carried)), holder.words)
    # One line per holder: a holder whose source value was not kept says no more of the value it takes instead.
    told: set[int] = set()
    for index in _in_document_order(holders, rank or {}, found):
        holder = holders[index]
        stated = _uuid_of(holder.node)
        if stated is None or holder.keeps_target():
            continue
        if _claim_key(stated) in claimed:
            lines.append(
                f"{holder.words}: the source's UUID {stated!r} is held by {claimed[_claim_key(stated)]} -- not kept"
            )
            if index in found:
                reported.add(found[index])
            told.add(id(holder))
            setattr(holder.node, UUID_FIELD, None)
            continue
        claimed[_claim_key(stated)] = holder.words
        if index in found:
            kept.add(found[index])
    _fill(holders, claimed, lines, told)
    return UuidSettlement(lines, frozenset(kept), frozenset(reported))


def _claim_key(value: str) -> str:
    return element_identity.uuid_identity(value)


def _fill(holders: Sequence[_Holder], claimed: dict[str, str], lines: list[str], told: set[int]) -> None:
    """Give every holder stating none its carried UUID where it is free, else a fresh one; *claimed* grows.

    A holder over a target part stating none stays without one, unless its file UUID was not kept (*told*).
    """
    for holder in holders:
        if _uuid_of(holder.node) is not None:
            continue
        carried = holder.carried
        if carried is None and holder.over_target and id(holder) not in told:
            continue
        if carried is not None and _claim_key(carried) not in claimed:
            setattr(holder.node, UUID_FIELD, carried)
            claimed[_claim_key(carried)] = holder.words
            continue
        if carried is not None and id(holder) not in told:
            holder_words = claimed[_claim_key(carried)]
            lines.append(
                f"{holder.words}: the replaced model's UUID {carried!r} is held by {holder_words} -- given a fresh one"
            )
        fresh = element_identity.mint_uuid()
        while _claim_key(fresh) in claimed:
            fresh = element_identity.mint_uuid()
        setattr(holder.node, UUID_FIELD, fresh)
        claimed[_claim_key(fresh)] = holder.words


def held_source_paths(
    written: Sequence[WrittenElement], registry: ModelRegistry, sources: Mapping[str, str]
) -> frozenset[str]:
    """Return the source paths of *sources* whose UUID a node of *written* states, each node at its own path."""
    holders = _holders(written, {}, ExistingUuids(), registry)
    return frozenset(_source_paths(holders, sources).values())


def holders_by_uuid(elements: Iterable[tuple[str, BaseModel]], registry: ModelRegistry) -> dict[str, str]:
    """Map each UUID the ``(layer, element)`` pairs of *elements* state, members included, to its first holder."""
    holders: dict[str, str] = {}
    for layer, element in elements:
        walked = element_uuid_nodes(layer, element, registry)
        if walked is None:
            continue
        for _steps, words, node in walked[1]:
            value = _uuid_of(node)
            if value is not None:
                holders.setdefault(value, words)
    return holders


def paired_uuid_nodes(
    layer: str, existing: BaseModel, incoming: BaseModel, registry: ModelRegistry
) -> list[tuple[str, BaseModel | None, BaseModel]]:
    """Pair every node of *incoming* carrying ``uuid`` with its counterpart in *existing*, one element of *layer*.

    Returns ``(words naming the node, the counterpart or None, the node)`` in *incoming*'s walk order. A counterpart is
    the node of the same member path, paired by occurrence where the path repeats; an element of another kind pairs
    nothing.
    """
    walked_existing = element_uuid_nodes(layer, existing, registry)
    walked_incoming = element_uuid_nodes(layer, incoming, registry)
    if walked_existing is None or walked_incoming is None:
        return []
    held = _by_member(walked_existing[1])
    pairs = _by_occurrence(walked_incoming[1], held)
    return [(words, counterpart, node) for (_steps, words, node), counterpart, _found in pairs]


def collapsed_onto_kept(
    source_uuids: Mapping[str, str], kept: Iterable[str], collapsed: Mapping[str, str]
) -> frozenset[str]:
    """Return the paths of *source_uuids* collapsed into a *kept* path stating the same value: no loss.

    *collapsed* maps a declaration mapped in another's place to the path it was mapped as (a merged group's other
    member, a collapsed twin), a path below it read below that path; a path stating the value of a kept path
    under the same parent is a duplicate collapsed into it (an access point). A differing value is a loss.
    """
    kept_paths = frozenset(kept)
    beside = {(_parent(path), source_uuids[path]) for path in kept_paths if path in source_uuids}
    folded: set[str] = set()
    for path, value in source_uuids.items():
        if path in kept_paths:
            continue
        survivor = _mapped_as(path, collapsed)
        if (survivor in kept_paths and source_uuids.get(survivor) == value) or (_parent(path), value) in beside:
            folded.add(path)
    return frozenset(folded)


def _parent(path: str) -> str:
    return path.rpartition("/")[0]


def _mapped_as(path: str, collapsed: Mapping[str, str]) -> str:
    """Return *path* read below the path its nearest collapsed ancestor (or itself) was mapped as."""
    prefix = path
    while prefix:
        if prefix in collapsed:
            return collapsed[prefix] + path[len(prefix) :]
        prefix = _parent(prefix)
    return path


def uncarried_uuid_entries(
    source_uuids: Mapping[str, str], carried: Iterable[str], pending: Iterable[str] = ()
) -> list[SkipEntry]:
    """Return one F13 entry per source path of *source_uuids* not among the *carried* paths, in document order.

    A path is carried where a written node keeps its UUID or a line names it as not kept; a path of *pending* is an
    element still held for a later pass, which writes it with its UUID or reports it whole.
    """
    carried_paths = frozenset(carried)
    pending_paths = frozenset(pending)
    log = SkipLog()
    for path in source_uuids:
        if path not in carried_paths and path not in pending_paths:
            report_uncarried_uuid(path, log)
    return log.entries
