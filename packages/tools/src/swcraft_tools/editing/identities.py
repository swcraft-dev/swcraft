"""The identity pass: every UUID a change set leaves is kept, inherited, minted or refused, before a file is written.

It runs after pass B and pass C and before materialization, over the touched elements only, and is the one place
the editing path mints. For every element and member of those elements whose kind declares ``uuid``:

1. a baseline address holding ``U`` whose staged value states none gets ``U`` back, except where this change set
   cleared the field (an ``update`` stating ``uuid`` null at this node, at whatever depth of its value; an omitted
   ``uuid`` is no clear) and another baseline address holds ``U`` too: the repair, minted for (rule 4);
2. a baseline address holding ``U`` whose staged value states ``V != U`` takes ``V`` only where another baseline
   address holds ``U`` too, in any spelling ``element_identity.uuid_identity`` reads as ``U`` (the repair);
   anywhere else, as for a clear outside the repair, ``immutable-field``;
2a. a baseline address holding none whose staged value states ``V`` takes ``V``; stating none, it stays without;
3. a new address that is the created half of an element or member rename and states none takes the removed half's
   UUID, its nested members those of the removed half's members of the same identity, unless an untouched or kept
   address holds it; a created half stating a value of its own takes it, as any create does, and rule 5 judges it;
4. a new address nothing above gave a value is minted for, the created half of a rename whose removed half held
   none included: a rename touches the element, so it gets one;
5. a UUID stated on a new address, or taken under rules 2 and 2a, that another surviving address holds too, in
   any spelling of it, is ``identity-conflict``, a value a rename inherits under rule 3 included. A duplicate the
   baseline already held is pass D's, not this rule's;
6. a task entry gone from a task and one arrived in it pair under rule 3 when both resolve to one target through
   the change set's renames (:class:`_RenameContext`); a move to another task pairs nothing, so it states its UUID.

A member of a ``whole_value`` list is an **occurrence**, matched to the baseline's by the UUID it states, then in
list order, what is left being new; a list the operations name is followed through them (:class:`_Clears`), so an
occurrence keeps the continuation and the clear its update stated whatever a later create or remove does. Not
reached: a ``remove`` names a whole-value member by its value, so of two equal events it takes the first; a rename
bundled with an edit is no rename, so its created half is minted for unless it states the old one.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence, Set
from dataclasses import dataclass
from functools import cached_property
from typing import Any, Literal

from swcraft_tools import element_identity
from swcraft_tools.editing import registry as reg
from swcraft_tools.editing.address import (
    Address,
    FieldStep,
    KeyStep,
    MemberStep,
    PathStep,
    collection_at,
    identity_key,
    member_identity_of,
    member_indices,
    member_matches,
)
from swcraft_tools.editing.apply import (
    IDENTITY_CONFLICT,
    IMMUTABLE_FIELD,
    StagedModel,
    TouchedElement,
    element_kind_of,
)
from swcraft_tools.editing.protocol import (
    REST_AS_HELD,
    ChangeOperation,
    CreateOperation,
    RemoveOperation,
    UpdateOperation,
    Violation,
)
from swcraft_tools.editing.renames import element_rename_pairs, identity_stripped, unique_pairing
from swcraft_tools.element_identity import UUID_FIELD
from swcraft_tools.scheduling_identity import SchedulingIdentities, identities_from
from swcraft_tools.schema import Composition, CompositionMember, Runnable, SWComponent, TaskRunnableRef

__all__ = ["settle_identities"]

#: How a staged node relates to the baseline: it IS a baseline address (``held``), it continues a removed one
#: under a rename (``paired``), or it continues nothing (``new``).
_Mode = Literal["held", "paired", "new"]

#: What the pass does at one node.
_Action = Literal["keep", "take", "inherit", "mint", "refuse"]

#: A node's place: layer, element, path and which of the equal members at that path it is.
_Place = tuple[str, str | None, tuple[PathStep, ...], int]


@dataclass(frozen=True)
class _Pair:
    """A staged value beside the baseline value it continues, ``None`` where it continues none."""

    after: Any
    before: Any
    mode: _Mode


@dataclass(frozen=True)
class _Node:
    """One element or member whose kind declares ``uuid``: where it is, and its staged and baseline values."""

    layer: str
    element: str
    path: tuple[PathStep, ...]
    pair: _Pair
    #: A member of a ``whole_value`` list has no addressable interior, so it is answered at its own address.
    whole_value: bool = False
    #: Which of the equal members at :attr:`path` this is, counted from 0 in staged list order.
    occurrence: int = 0

    @property
    def stated(self) -> str | None:
        return self.pair.after.get(UUID_FIELD)

    @property
    def held(self) -> str | None:
        return self.pair.before.get(UUID_FIELD) if isinstance(self.pair.before, Mapping) else None

    @property
    def address(self) -> Address:
        path = self.path if self.whole_value else (*self.path, FieldStep(UUID_FIELD))
        return Address(layer=self.layer, element=self.element, path=path)

    @property
    def place(self) -> _Place:
        return (self.layer, self.element, self.path, self.occurrence)

    @property
    def words(self) -> str:
        head = f"element '{self.element}' of layer `{self.layer}`"
        return f"{head} at `{'/'.join(_step_words(step) for step in self.path)}`" if self.path else head


def _step_words(step: PathStep) -> str:
    """Return one path step as a message shows it: a field's name, a key, a member's identity."""
    if isinstance(step, FieldStep):
        return step.field
    if isinstance(step, KeyStep):
        return step.key
    member = step.member
    return member if isinstance(member, str) else json.dumps(member, sort_keys=True, default=str)


class _Walk:
    """The nodes of one element, depth first, the element first; each member paired with what it continues."""

    def __init__(
        self, registry: reg.Registry, layer: str, element: str, clears: _Clears | None, renames: _RenameContext | None
    ) -> None:
        self.registry = registry
        self.layer = layer
        self.element = element
        self.clears = clears
        self.renames = renames
        self.nodes: list[_Node] = []

    def value(
        self, kind: reg.ElementKindDescriptor, pair: _Pair, path: tuple[PathStep, ...], whole: bool, occurrence: int = 0
    ) -> None:
        """Record *pair* when *kind* declares ``uuid``, then everything nested in it."""
        if not isinstance(pair.after, Mapping):
            return
        if kind.get_field(UUID_FIELD) is not None:
            self.nodes.append(_Node(self.layer, self.element, path, pair, whole, occurrence))
        for descriptor in kind.fields:
            held = pair.after.get(descriptor.name)
            before = pair.before.get(descriptor.name) if isinstance(pair.before, Mapping) else None
            below = (*path, FieldStep(descriptor.name))
            if descriptor.element_kind is not None:
                nested = self.registry.element_kind(descriptor.element_kind)
                self.value(nested, _continued(pair, held, before), below, False)
            elif descriptor.collection is not None and descriptor.collection.member_kinds:
                seen: Counter[Any] = Counter()
                continued = self.clears.continued(self.layer, self.element, below) if self.clears else None
                values = _Pair(held, before, pair.mode)
                for step, member in _members(descriptor.collection, values, self.registry, continued, self.renames):
                    occurrence = seen[_step_key(step)]
                    seen[_step_key(step)] += 1
                    kind_of_member = reg.member_kind_of(descriptor.collection, member.after, self.registry)
                    if kind_of_member is not None:
                        whole_value = descriptor.collection.member_identity == "whole_value"
                        self.value(kind_of_member, member, (*below, step), whole_value, occurrence)


def _continued(pair: _Pair, after: Any, before: Any) -> _Pair:
    """Return a value nested at one place in *pair*'s two sides, continuing the baseline's where there is one."""
    return _Pair(after, before, pair.mode if before is not None else "new")


def _step_key(step: PathStep) -> Any:
    """Return a hashable key of *step*: equal members of a ``whole_value`` list share one."""
    return identity_key(step.member) if isinstance(step, MemberStep) else step


def _members(
    collection: reg.CollectionDescriptor,
    values: _Pair,
    registry: reg.Registry,
    continued: list[int | None] | None,
    renames: _RenameContext | None,
) -> Iterator[tuple[PathStep, _Pair]]:
    """Yield each staged member of one collection with its step and the baseline member it continues.

    *values* holds the collection's staged and baseline values; *continued* is the baseline position each member of
    a followed ``whole_value`` list continues (:class:`_Clears`).
    """
    pair, after, before = values, values.after, values.before
    if collection.kind == "map":
        held = before if isinstance(before, Mapping) else {}
        for key, member in (after if isinstance(after, Mapping) else {}).items():
            yield KeyStep(key), _continued(pair, member, held.get(key))
        return
    staged = after if isinstance(after, list) else []
    baseline = before if isinstance(before, list) else []
    if collection.member_identity == "whole_value":
        positions = continued if continued is not None else _occurrence_positions(collection, staged, baseline)
        matched = [(None if position is None else baseline[position], False) for position in positions]
    else:
        matched = _by_identity(collection, staged, baseline, registry, renames if pair.mode != "new" else None)
    for member, (held_member, renamed) in zip(staged, matched, strict=True):
        step = MemberStep(member_identity_of(member, collection))
        if renamed:
            yield step, _Pair(member, held_member, "paired")
        else:
            yield step, _continued(pair, member, held_member)


def _by_identity(
    collection: reg.CollectionDescriptor,
    staged: list[Any],
    baseline: list[Any],
    registry: reg.Registry,
    renames: _RenameContext | None,
) -> list[tuple[Any, bool]]:
    """Return, per staged member, the baseline member of its identity, else the one it renames, and whether renamed.

    *renames* is ``None`` where nothing is paired: a new element's members continue none.
    """

    def key(member: Any) -> Any:
        return identity_key(member_identity_of(member, collection))

    held: dict[Any, Any] = {}
    for member in baseline:
        held.setdefault(key(member), member)
    matched: list[tuple[Any, bool]] = [(held.get(key(member)), False) for member in staged]
    if renames is None:
        return matched
    gone, arrived = _gone_and_arrived(collection, staged, baseline)
    if not gone or not arrived:
        return matched
    pairs = _content_pairs(collection, gone, arrived, registry)
    if renames.holds_entries(collection):
        paired_gone = {was for was, _now in pairs}
        paired_arrived = {now for _was, now in pairs}
        pairs += renames.entry_pairs(
            {name: member for name, member in gone.items() if name not in paired_gone},
            {name: member for name, member in arrived.items() if name not in paired_arrived},
        )
    position = {key(member): index for index, member in reversed(list(enumerate(staged)))}
    for was, now in pairs:
        matched[position[now]] = (gone[was], True)
    return matched


def _gone_and_arrived(
    collection: reg.CollectionDescriptor, staged: list[Any], baseline: list[Any]
) -> tuple[dict[Any, Any], dict[Any, Any]]:
    """Return the baseline members no staged one continues and the staged ones no baseline one holds, by identity."""

    def key(member: Any) -> Any:
        return identity_key(member_identity_of(member, collection))

    staged_keys = {key(member) for member in staged}
    baseline_keys = {key(member) for member in baseline}
    gone: dict[Any, Any] = {}
    for member in baseline:
        if key(member) not in staged_keys:
            gone.setdefault(key(member), member)
    arrived: dict[Any, Any] = {}
    for member in staged:
        if key(member) not in baseline_keys:
            arrived.setdefault(key(member), member)
    return gone, arrived


def _content_pairs(
    collection: reg.CollectionDescriptor, gone: Mapping[Any, Any], arrived: Mapping[Any, Any], registry: reg.Registry
) -> list[tuple[Any, Any]]:
    """Return ``(gone identity, arrived identity)`` for each member rename: one content, uniquely paired."""
    removed: dict[str, list[Any]] = {}
    created: dict[str, list[Any]] = {}
    for side, members in ((removed, gone), (created, arrived)):
        for name, member in members.items():
            content = _content(collection, member, registry)
            if content is not None:
                side.setdefault(content, []).append(name)
    pairs, _ambiguities = unique_pairing(removed, created)
    return [(was, now) for _shape, was, now in pairs]


def _content(collection: reg.CollectionDescriptor, value: Any, registry: reg.Registry) -> str | None:
    """Return a member's rename content, or ``None`` where it cannot be rendered, which materialization then refuses."""
    kind = reg.member_kind_of(collection, value, registry)
    try:
        return identity_stripped(value if kind is None else reg.declared_uuid_stripped(value, kind, registry))
    except ValueError:
        return None


def _occurrence_positions(
    collection: reg.CollectionDescriptor, staged: list[Any], baseline: list[Any]
) -> list[int | None]:
    """Return the baseline position each staged occurrence of a whole-value list is, matched by UUID then order."""

    def key(member: Any) -> Any:
        return identity_key(member_identity_of(member, collection))

    taken: set[int] = set()
    matched: list[int | None] = [None] * len(staged)
    for by_uuid in (True, False):
        for index, member in enumerate(staged):
            stated = member.get(UUID_FIELD) if isinstance(member, Mapping) else None
            if matched[index] is not None or (by_uuid and stated is None):
                continue
            for position, held in enumerate(baseline):
                same_uuid = isinstance(held, Mapping) and held.get(UUID_FIELD) == stated
                if position not in taken and key(held) == key(member) and (same_uuid or not by_uuid):
                    matched[index] = position
                    taken.add(position)
                    break
    return matched


def _element_nodes(
    registry: reg.Registry, layer: str, element: str, pair: _Pair, reading: _Reading | None = None
) -> list[_Node]:
    """Return every node of one element, the element first; *reading*: what the change set clears and renames."""
    walk = _Walk(registry, layer, element, reading.clears if reading else None, reading.renames if reading else None)
    walk.value(element_kind_of(registry.layer(layer), pair.after, registry=registry), pair, (), False)
    return walk.nodes


class _Index:
    """The UUIDs of the baseline: how many addresses hold each, and the nodes of the untouched elements holding one."""

    def __init__(self, staged: StagedModel, touched: Sequence[TouchedElement]) -> None:
        self._staged = staged
        self._touched = {(element.layer, element.identity) for element in touched}

    @cached_property
    def _walked(self) -> tuple[Counter[str], dict[str, list[_Node]]]:
        counts: Counter[str] = Counter()
        untouched: dict[str, list[_Node]] = {}
        registry = self._staged.registry
        for layer in registry.layers:
            if not any(kind.get_field(UUID_FIELD) is not None for kind in layer.element_kinds):
                continue
            for identity, value in self._staged.baseline[layer.name].items():
                for node in _element_nodes(registry, layer.name, identity, _Pair(value, None, "new")):
                    if node.stated is None:
                        continue
                    key = element_identity.uuid_identity(node.stated)
                    counts[key] += 1
                    if (layer.name, identity) not in self._touched:
                        untouched.setdefault(key, []).append(node)
        return counts, untouched

    def shared(self, uuid: str) -> bool:
        """Return whether two or more baseline addresses hold *uuid*, in any spelling of it."""
        return self._walked[0][element_identity.uuid_identity(uuid)] > 1

    def untouched(self) -> dict[str, list[_Node]]:
        """Return each UUID an element the change set does not touch holds, by its compared form, with its holders."""
        return {uuid: list(holders) for uuid, holders in self._walked[1].items()}


@dataclass
class _Occurrence:
    """One member of a ``whole_value`` list, followed through the change set's operations in order.

    ``value`` is the member as it stands, ``before`` the baseline position it continues (``None``: new), ``cleared``
    whether the update that put it there stated its ``uuid`` null.
    """

    value: Any
    before: int | None
    cleared: bool = False


@dataclass
class _Followed:
    """A ``whole_value`` list as the operations so far leave it; ``continued``: every ``before`` is known."""

    occurrences: list[_Occurrence]
    continued: bool


#: A place an operation names: layer, element and path.
_At = tuple[str, str | None, tuple[PathStep, ...]]


class _Clears:
    """What the change set's operations clear, read against the staged state they leave.

    A clear is a ``uuid`` stated null in an ``update``'s value, at any depth (:class:`_Statement`): at the field
    itself, on the member or nested element the update names, or on any node of a kind declaring ``uuid`` inside
    it, a member of a list or map it restates included; an omitted ``uuid`` states nothing, so it restores. A
    member of a ``whole_value`` list is followed through every later ``create`` (appended) and ``remove`` (its first
    equal occurrence) of that list, so a clear stays on the occurrence it was stated on, which continues the
    occurrence it replaces. An operation at or above a cleared place replaces the clear. Not reached: a ``create``'s
    value, whose nodes are new and minted for anyway; a node inside a ``whole_value`` member; and a list an earlier
    operation above it replaced, whose continuations are the final state's matched by UUID, then order.
    """

    def __init__(self, staged: StagedModel, operations: Sequence[ChangeOperation]) -> None:
        self._staged = staged
        self._places: set[_At] = set()
        #: Each followed list; ``None`` where an operation above it replaced its content.
        self._lists: dict[_At, _Followed | None] = {}
        self._named: list[_At] = []
        for operation in operations:
            self._apply(operation)

    def cleared(self) -> set[_Place]:
        """Return the place of every node whose ``uuid`` the change set clears, in the staged state it leaves."""
        places: set[_Place] = {(*place, 0) for place in self._places}
        for (layer, element, path), followed in self._lists.items():
            collection = collection_at(layer, path, registry=self._staged.registry)
            if followed is None or collection is None or not self._staged_as_followed((layer, element, path)):
                continue
            seen: Counter[Any] = Counter()
            for occurrence in followed.occurrences:
                step = MemberStep(member_identity_of(occurrence.value, collection))
                index = seen[_step_key(step)]
                seen[_step_key(step)] += 1
                if occurrence.cleared:
                    places.add((layer, element, (*path, step), index))
        return places

    def continued(self, layer: str, element: str, path: tuple[PathStep, ...]) -> list[int | None] | None:
        """Return the baseline position each staged member of the list at *path* continues, where it is followed."""
        followed = self._lists.get((layer, element, path))
        if followed is None or not followed.continued or not self._staged_as_followed((layer, element, path)):
            return None
        return [occurrence.before for occurrence in followed.occurrences]

    def _staged_as_followed(self, at: _At) -> bool:
        """Say whether the staged list at *at* holds the followed members, in order: else nothing of it is read."""
        layer, element, path = at
        followed = self._lists.get(at)
        collection = collection_at(layer, path, registry=self._staged.registry)
        staged = self._staged.get(self._staged.registry.layer(layer), element)
        members = _list_at(staged, layer, path, self._staged.registry)
        return (
            followed is not None
            and collection is not None
            and members is not None
            and len(members) == len(followed.occurrences)
            and all(
                member_matches(member, collection, occurrence.value)
                for member, occurrence in zip(members, followed.occurrences, strict=True)
            )
        )

    def _apply(self, operation: ChangeOperation) -> None:
        address = operation.address
        at: _At = (address.layer, address.element, tuple(address.path))
        path = at[2]
        collection = collection_at(at[0], path[:-1], registry=self._staged.registry) if path else None
        last = path[-1] if path else None
        member = isinstance(last, MemberStep) and collection is not None and collection.member_identity == "whole_value"
        # What an update states is read before the places it replaces are forgotten: a restated whole-value list
        # continues the occurrences it replaces.
        statement = _Statement(self)
        if isinstance(operation, UpdateOperation) and not member:
            statement.clears_in_update(at, operation.value)
        self._drop_at_or_below(at)
        if member and isinstance(last, MemberStep) and collection is not None:
            self._member_operation(operation, (at[0], at[1], path[:-1]), last, collection)
        self._places |= statement.places
        self._lists.update(statement.lists)
        self._named.append(at)

    def _drop_at_or_below(self, at: _At) -> None:
        """Forget every clear, and the content of every followed list, the operation at *at* replaces."""

        def below(place: _At, strict: bool) -> bool:
            inside = place[:2] == at[:2] and place[2][: len(at[2])] == at[2]
            return inside and (len(place[2]) > len(at[2]) or not strict)

        self._places = {place for place in self._places if not below(place, strict=False)}
        for place in self._lists:
            if below(place, strict=True):
                self._lists[place] = None

    def _member_operation(
        self, operation: ChangeOperation, at: _At, step: MemberStep, collection: reg.CollectionDescriptor
    ) -> None:
        followed = self._followed(at)
        if followed is None:
            return
        occurrences = followed.occurrences
        if isinstance(operation, CreateOperation):
            occurrences.append(_Occurrence(operation.value, None))
        elif isinstance(operation, RemoveOperation):
            index = next(
                (
                    position
                    for position, held in enumerate(occurrences)
                    if member_matches(held.value, collection, step.member)
                ),
                None,
            )
            if index is not None:
                del occurrences[index]

    def _followed(self, at: _At) -> _Followed | None:
        """Return the list at *at* as the operations so far leave it, read off the baseline on first use."""
        if at not in self._lists:
            layer, element, path = at
            above = any(
                named[:2] == at[:2] and len(named[2]) < len(path) and path[: len(named[2])] == named[2]
                for named in self._named
            )
            held = self._staged.baseline.get(layer, {}).get(element) if element is not None else None
            members = None if above else _list_at(held, layer, path, self._staged.registry)
            self._lists[at] = (
                None
                if members is None
                else _Followed([_Occurrence(member, position) for position, member in enumerate(members)], True)
            )
        return self._lists[at]


class _Statement:
    """The clears one ``update``'s value states: every place in it whose kind declares ``uuid`` stating it null.

    ``places`` holds each such place outside a ``whole_value`` list, ``lists`` each ``whole_value`` list the value
    states, its occurrences matched to the list as the operations before it leave it.
    """

    def __init__(self, clears: _Clears) -> None:
        self.clears = clears
        self.registry = clears._staged.registry
        self.places: set[_At] = set()
        self.lists: dict[_At, _Followed] = {}

    def clears_in_update(self, at: _At, value: Any) -> None:
        """Read the clears *value* states at *at*, the address of an ``update``."""
        layer, element, path = at
        if path and path[-1] == FieldStep(UUID_FIELD):
            if value is None:
                self.places.add((layer, element, path[:-1]))
            return
        collection = collection_at(layer, path, registry=self.registry) if path else None
        if collection is not None and isinstance(path[-1], FieldStep):
            self.clears_in_collection(at, value, collection)
            return
        kind = _kind_at(self.registry, layer, path, value)
        if kind is not None:
            self.clears_in_value(at, value, kind)

    def clears_in_value(self, at: _At, value: Any, kind: reg.ElementKindDescriptor) -> None:
        """Read the clears of *value*, of *kind*, stated at *at*, and of every field it states."""
        if not isinstance(value, Mapping):
            return
        layer, element, path = at
        if kind.get_field(UUID_FIELD) is not None and _states_null(value):
            self.places.add(at)
        for descriptor in kind.fields:
            if descriptor.name not in value:
                continue
            below = (layer, element, (*path, FieldStep(descriptor.name)))
            if descriptor.collection is not None and descriptor.collection.member_kinds:
                self.clears_in_collection(below, value[descriptor.name], descriptor.collection)
            elif descriptor.element_kind is not None:
                self.clears_in_value(below, value[descriptor.name], self.registry.element_kind(descriptor.element_kind))

    def clears_in_collection(self, at: _At, value: Any, collection: reg.CollectionDescriptor) -> None:
        """Read the clears of the members *value* states for the collection at *at*."""
        layer, element, path = at
        if isinstance(value, Mapping):
            for key, member in value.items():
                kind = reg.member_kind_of(collection, member, self.registry)
                if kind is not None:
                    self.clears_in_value((layer, element, (*path, KeyStep(key))), member, kind)
            return
        if not isinstance(value, list):
            return
        if collection.member_identity == "whole_value":
            followed = self.clears._followed(at)
            held = followed.occurrences if followed is not None else []
            positions = _occurrence_positions(collection, value, [occurrence.value for occurrence in held])
            self.lists[at] = _Followed(
                [
                    _Occurrence(member, None if position is None else held[position].before, _states_null(member))
                    for member, position in zip(value, positions, strict=True)
                ],
                continued=followed is not None and followed.continued,
            )
            return
        for member in value:
            kind = reg.member_kind_of(collection, member, self.registry)
            if kind is not None:
                step = MemberStep(member_identity_of(member, collection))
                self.clears_in_value((layer, element, (*path, step)), member, kind)


def _kind_at(
    registry: reg.Registry, layer: str, path: tuple[PathStep, ...], value: Any
) -> reg.ElementKindDescriptor | None:
    """Return the kind *value*, stated at *path* of an element of *layer*, is; ``None`` where it holds none."""
    kinds: tuple[reg.ElementKindDescriptor, ...] = registry.layer(layer).top_level_kinds
    if not path:
        return reg.kind_among(kinds, registry.layer(layer).discriminator, value)
    collection: reg.CollectionDescriptor | None = None
    for index, step in enumerate(path, start=1):
        if isinstance(step, FieldStep):
            declared = [d for d in (kind.get_field(step.field) for kind in kinds) if d is not None]
            if not declared:
                return None
            descriptor = next((d for d in declared if d.collection is not None), declared[0])
            collection = descriptor.collection
            nested = descriptor.element_kind
            kinds = (registry.element_kind(nested),) if nested is not None and collection is None else ()
        elif collection is not None and collection.member_kinds:
            kinds = tuple(registry.element_kind(name) for name in collection.member_kinds)
            if index == len(path):
                return reg.member_kind_of(collection, value, registry)
            collection = None
        else:
            return None
    return kinds[0] if len(kinds) == 1 else None


def _list_at(value: Any, layer: str, path: tuple[PathStep, ...], registry: reg.Registry) -> list[Any] | None:
    """Return the list at *path* inside the element *value* of *layer*, or ``None`` where it holds none there."""
    for index, step in enumerate(path):
        if isinstance(step, MemberStep):
            collection = collection_at(layer, path[:index], registry=registry)
            matches = member_indices(value, collection, step.member) if collection is not None else ()
            value = value[matches[0]] if matches else None
        else:
            name = step.field if isinstance(step, FieldStep) else step.key
            value = value.get(name) if isinstance(value, Mapping) else None
    return value if isinstance(value, list) else None


def _states_null(value: Any) -> bool:
    return isinstance(value, Mapping) and UUID_FIELD in value and value[UUID_FIELD] is None


def _decide(node: _Node, cleared: bool, index: _Index) -> tuple[_Action, str | None]:
    """Apply rules 1 to 4 at one node: return what it does, and the value it holds or would."""
    stated, held = node.stated, node.held
    if node.pair.mode == "new":
        return ("mint", None) if stated is None else ("take", stated)
    if node.pair.mode == "paired":
        if stated is None:
            return ("inherit", held) if held is not None else ("mint", None)
        return ("keep", stated) if stated == held else ("take", stated)
    if held is None:
        return ("keep", None) if stated is None else ("take", stated)
    if stated == held:
        return "keep", held
    if stated is None and not cleared:
        return "keep", held
    if index.shared(held):
        return ("mint", None) if stated is None else ("take", stated)
    return "refuse", held


def _immutable(node: _Node, held: str, operations: Sequence[ChangeOperation]) -> Violation:
    what = "clearing it" if node.stated is None else "changing it"
    return Violation(
        error=IMMUTABLE_FIELD,
        message=(
            f"leave '{UUID_FIELD}' out of the change to keep '{held}', held at {node.words}"
            f"{_the_rest(node, operations)}; a "
            f"'{UUID_FIELD}' is immutable, {what} repairs a duplicate only, and no other element or member holds this "
            "value"
        ),
        addresses=(node.address,),
    )


def _the_rest(node: _Node, operations: Sequence[ChangeOperation]) -> str:
    """What an ``update`` sent again without this ``uuid`` has to carry; ``""`` where none replaced *node*."""
    replaced = any(
        isinstance(operation, UpdateOperation)
        and (operation.address.layer, operation.address.element) == (node.layer, node.element)
        and node.path[: len(operation.address.path)] == operation.address.path
        for operation in operations
    )
    return f"; {REST_AS_HELD}" if replaced else ""


def _conflict(
    node: _Node, uuid: str, holders: list[_Node], kept: Set[str], operations: Sequence[ChangeOperation]
) -> Violation:
    other = next(holder for holder in holders if holder is not node)
    return Violation(
        error=IDENTITY_CONFLICT,
        message=(
            f"{_without_the_stated(node, kept)}{_the_rest(node, operations)}; the UUID '{uuid}' stated at "
            f"{node.words} is held by {other.words} too, and a UUID identifies one element or member"
        ),
        addresses=(node.address,),
    )


def _without_the_stated(node: _Node, kept: Set[str]) -> str:
    """Return what to do instead of stating a taken UUID at *node*, and what it then holds (rules 1 to 4).

    *kept* holds, in their compared form, the UUIDs the model keeps and those a rename carries over.
    """
    if node.pair.mode == "held" and node.held is not None:
        # Two baseline addresses hold this one: left out, the duplicate would stand.
        return f"clear '{UUID_FIELD}' with an update that states it null, and a fresh one is minted"
    omit = f"leave '{UUID_FIELD}' out of the change"
    if node.pair.mode == "held":
        return f"{omit}, and this one stays without, or state a value nothing else holds"
    if node.pair.mode == "paired" and node.held is not None and element_identity.uuid_identity(node.held) not in kept:
        return f"{omit}, and the renamed one keeps '{node.held}'"
    return f"{omit}, and this one gets a value nothing else holds"


def _element_renames(staged: StagedModel, touched: Sequence[TouchedElement]) -> dict[tuple[str, str], str]:
    """Return the removed identity each created element renames, keyed ``(layer, created identity)``."""
    registry = staged.registry
    removed = [
        (element.layer, element.identity, reg.element_uuid_stripped(element.before, element.layer, registry))
        for element in touched
        if element.after is None
    ]
    created = [
        (element.layer, element.identity, reg.element_uuid_stripped(element.after, element.layer, registry))
        for element in touched
        if element.before is None
    ]
    if not removed or not created:
        return {}
    try:
        return {(layer, now): was for layer, was, now in element_rename_pairs(removed, created).pairs}
    except ValueError:
        return {}  # a value no rename content renders; materialization refuses it with its own code


def _continued_pairs(
    staged: StagedModel, touched: Sequence[TouchedElement], renamed: Mapping[tuple[str, str], str]
) -> Iterator[tuple[TouchedElement, _Pair]]:
    """Yield each touched element the staged model still holds, paired with the baseline value it continues."""
    registry = staged.registry
    for element in touched:
        if element.after is None:
            continue
        after = staged.get(registry.layer(element.layer), element.identity)
        was = renamed.get((element.layer, element.identity))
        if element.before is not None:
            yield element, _Pair(after, element.before, "held")
        elif was is not None:
            yield element, _Pair(after, staged.baseline[element.layer][was], "paired")
        else:
            yield element, _Pair(after, None, "new")


@dataclass(frozen=True)
class _Reading:
    """What the change set's operations clear, and what it renames: the two readings a walk is given."""

    clears: _Clears
    renames: _RenameContext


#: A task entry's target: the occurrence's chain of ``(composition, member)`` from the root (``None`` for a type
#: placed nowhere), the component type and the runnable.
_Target = tuple[tuple[tuple[str | None, str], ...] | None, str, str]


def _field_holding(registry: reg.Registry, owner: type, member: type) -> str:
    """Return the field of *owner*'s kind whose collection holds *member*'s kind."""
    owner_kind, member_kind = registry.kind_of_model(owner), registry.kind_of_model(member)
    # The schema declares both kinds and the collection, so every registry holds them.
    assert owner_kind is not None and member_kind is not None
    return next(
        field.name
        for field in owner_kind.fields
        if field.collection is not None and field.collection.member_kinds == (member_kind.kind,)
    )


class _RenameContext:
    """The renames one change set makes, read before the walk, and the task entries they pair (rule 6).

    A gone entry is resolved against the baseline and an arrived one against the staged model, each through
    :mod:`swcraft_tools.scheduling_identity`, to its target; the gone one's names are then mapped through the
    element renames and, per composition and per component, the member renames, so renaming ``p`` in one
    composition never touches another's ``p``. Two entries pair when their targets are equal, one to one. An entry
    the resolver refuses, or any entry under an undefined walk, has no target and pairs nothing.
    """

    def __init__(
        self, staged: StagedModel, touched: Sequence[TouchedElement], renamed: Mapping[tuple[str, str], str]
    ) -> None:
        registry = staged.registry
        self._staged, self._touched, self._created_renames = staged, touched, renamed
        entry = registry.kind_of_model(TaskRunnableRef)
        composition = registry.kind_of_model(Composition)
        # The schema declares both kinds and the entry's component reference, so every registry holds them.
        assert entry is not None and composition is not None
        reference = entry.get_field("swc")
        assert reference is not None and reference.reference is not None
        self._entry_kind = entry.kind
        self._composition_layer = composition.layer
        self._component_layer = reference.reference.layer
        # The collections whose member renames a target follows: a composition's members, a component's runnables.
        self._members_field = _field_holding(registry, Composition, CompositionMember)
        self._runnables_field = _field_holding(registry, SWComponent, Runnable)
        self._elements = {(layer, was): now for (layer, now), was in renamed.items()}

    @cached_property
    def _members(self) -> dict[tuple[str, str, str], dict[str, str]]:
        """Return the member renames, ``(layer, baseline identity, field)`` to old name to new name.

        Read on the first entry pairing only, and only for a composition's members and a component's runnables.
        """
        followed = {self._composition_layer: self._members_field, self._component_layer: self._runnables_field}
        renames: dict[tuple[str, str, str], dict[str, str]] = {}
        for element, pair in _continued_pairs(self._staged, self._touched, self._created_renames):
            field = followed.get(element.layer)
            if pair.mode != "new" and field is not None:
                renames.update(self._member_renames(element.layer, pair, field))
        return renames

    def _member_renames(self, layer: str, pair: _Pair, field: str) -> dict[tuple[str, str, str], dict[str, str]]:
        registry = self._staged.registry
        descriptor = element_kind_of(registry.layer(layer), pair.after, registry=registry).get_field(field)
        collection = descriptor.collection if descriptor is not None else None
        staged, baseline = pair.after.get(field), pair.before.get(field)
        if collection is None or not isinstance(staged, list) or not isinstance(baseline, list):
            return {}
        gone, arrived = _gone_and_arrived(collection, staged, baseline)
        pairs = _content_pairs(collection, gone, arrived, registry)
        if not pairs:
            return {}
        was = pair.before.get(registry.layer(layer).identity_field)
        return {
            (layer, was, field): {
                member_identity_of(gone[old], collection): member_identity_of(arrived[new], collection)
                for old, new in pairs
            }
        }

    def holds_entries(self, collection: reg.CollectionDescriptor) -> bool:
        """Return whether *collection* is a task's list of entries."""
        return collection.member_kinds == (self._entry_kind,)

    def entry_pairs(self, gone: Mapping[Any, Any], arrived: Mapping[Any, Any]) -> list[tuple[Any, Any]]:
        """Return ``(gone identity, arrived identity)`` for each gone and arrived entry of one task that pair."""
        resolvers = self._resolvers
        if resolvers is None:
            return []
        removed: dict[_Target, list[Any]] = {}
        created: dict[_Target, list[Any]] = {}
        before, after = resolvers
        for name, member in gone.items():
            target = _target(before, member)
            if target is not None:
                removed.setdefault(self._carried(target), []).append(name)
        for name, member in arrived.items():
            target = _target(after, member)
            if target is not None:
                created.setdefault(target, []).append(name)
        pairs, _ambiguities = unique_pairing(removed, created)
        return [(was, now) for _shape, was, now in pairs]

    @cached_property
    def _resolvers(self) -> tuple[SchedulingIdentities, SchedulingIdentities] | None:
        """Return the baseline's and the staged model's resolvers, ``None`` where a composition does not load."""
        layer = self._composition_layer
        try:
            before = [Composition.model_validate(value) for value in self._staged.baseline.get(layer, {}).values()]
            after = [Composition.model_validate(value) for value in self._staged.elements.get(layer, [])]
        except ValueError:
            return None  # pass D refuses the composition with its own code
        return identities_from(before), identities_from(after)

    def _carried(self, target: _Target) -> _Target:
        """Return a baseline target with every name the change set renames written as it is renamed."""
        chain, component, runnable = target
        compositions, components = self._composition_layer, self._component_layer
        if chain is not None:
            chain = tuple(
                (self._renamed(compositions, held), self._member(compositions, held, self._members_field, member))
                for held, member in chain
            )
        return (
            chain,
            self._elements.get((components, component), component),
            self._member(components, component, self._runnables_field, runnable),
        )

    def _renamed(self, layer: str, element: str | None) -> str | None:
        return None if element is None else self._elements.get((layer, element), element)

    def _member(self, layer: str, element: str | None, field: str, member: str) -> str:
        renamed = self._members.get((layer, element or "", field), {})
        return renamed.get(member, member)


def _target(resolver: SchedulingIdentities, entry: Any) -> _Target | None:
    """Return the target *entry* resolves to, or ``None`` where it resolves to none."""
    if not isinstance(entry, Mapping) or not isinstance(entry.get("runnable"), str):
        return None
    resolution = resolver.resolve(entry.get("swc"), entry.get("instance"))
    if resolution.refusal is not None or resolution.type is None:
        return None
    if resolution.identity[0] == "unplaced-type":
        return None, resolution.type, entry["runnable"]
    if resolution.identity[0] != "instance" or not isinstance(resolution.identity[1], str):
        return None
    chain: list[tuple[str | None, str]] = []
    composition = resolver.root
    for member in resolver.members_on(resolution.identity[1]):
        chain.append((composition, member.name))
        composition = member.composition
    return tuple(chain), resolution.type, entry["runnable"]


def _nodes(
    staged: StagedModel, touched: Sequence[TouchedElement], clears: _Clears, renamed: Mapping[tuple[str, str], str]
) -> list[_Node]:
    """Return every node of the touched elements the staged model still holds, each paired with what it continues."""
    reading = _Reading(clears, _RenameContext(staged, touched, renamed))
    nodes: list[_Node] = []
    for element, pair in _continued_pairs(staged, touched, renamed):
        nodes.extend(_element_nodes(staged.registry, element.layer, element.identity, pair, reading))
    return nodes


def settle_identities(
    staged: StagedModel, operations: Sequence[ChangeOperation], touched: Sequence[TouchedElement]
) -> tuple[tuple[Violation, ...], tuple[TouchedElement, ...]]:
    """Settle the UUID of every element and member of *touched* in *staged*, by the module's six rules.

    Args:
        staged: pass B's staged model; its touched elements are changed in place.
        operations: the change set's operations, for the clears of rule 1's repair and for what a refusal says.
        touched: pass B's touched elements.

    Returns:
        ``(violations, touched)``: the refusals in node order, and the touched elements of the settled model, from
        which an element the pass made equal to its baseline again has dropped. Nothing is changed when a
        violation is returned.
    """
    index = _Index(staged, touched)
    clears = _Clears(staged, operations)
    cleared = clears.cleared()
    nodes = _nodes(staged, touched, clears, _element_renames(staged, touched))
    decisions = [(node, *_decide(node, node.place in cleared, index)) for node in nodes]
    violations = [
        _immutable(node, value, operations)
        for node, action, value in decisions
        if action == "refuse" and value is not None
    ]
    if violations:
        return tuple(violations), tuple(touched)

    needs_index = any(action in ("take", "inherit") for _node, action, _value in decisions)
    holders = index.untouched() if needs_index else {}
    for node, action, value in decisions:
        if action == "keep" and value is not None:
            holders.setdefault(element_identity.uuid_identity(value), []).append(node)
    # A rename's inherited value is claimed before any stated one, so a create stating it conflicts.
    settled: list[tuple[_Node, str | None]] = []
    for node, action, value in decisions:
        if action == "inherit" and value is not None and element_identity.uuid_identity(value) not in holders:
            holders[element_identity.uuid_identity(value)] = [node]
            settled.append((node, value))
        elif action in ("inherit", "mint"):
            settled.append((node, None))
    kept = frozenset(holders)
    for node, action, value in decisions:
        if action == "take" and value is not None:
            holders.setdefault(element_identity.uuid_identity(value), []).append(node)
    conflicts = tuple(
        _conflict(node, value, holders[element_identity.uuid_identity(value)], kept, operations)
        for node, action, value in decisions
        if action == "take" and value is not None and len(holders[element_identity.uuid_identity(value)]) > 1
    )
    if conflicts:
        return conflicts, tuple(touched)

    for node, value in settled:
        node.pair.after[UUID_FIELD] = value if value is not None else element_identity.mint_uuid()
    for node, action, value in decisions:
        if action == "keep" and node.stated != value:
            node.pair.after[UUID_FIELD] = value
    return (), staged.touched()
