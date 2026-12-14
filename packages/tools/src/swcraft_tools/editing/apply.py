"""The in-memory apply, and the binding pass B decides over.

Operations are applied in memory, with **no I/O**; every mutated element is
re-validated through its Pydantic class.

**``touched`` means the value actually changed**, not that an operation named it;
it is always a subset of what the operations name.

**Pass B reports every violation in one round trip**; an operation whose address
does not resolve at that point is an :class:`InapplicableOperation` for pass C.

1. **The same-identity ban**: a ``remove`` and a ``create`` at the same identity
   in one change set is ``identity-conflict``.
2. **A ``whole_value`` list is a multiset**: a duplicate is never a conflict, a
   ``remove`` takes one occurrence, and its members are exempt from rule 1. A map
   is not: ``create`` only at an absent key, ``update`` only at a held one.
3. **A list ``create`` appends**: an address has no position. Reordering is an
   ``update`` of the whole collection, which must keep its member identities at
   every depth, omitted collections included.
4. **Every client value is bound against the registry**, at every depth and under
   every verb.

What a refusal advises is worded in :mod:`~swcraft_tools.editing.refusal_advice`; this module decides what is refused.
"""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Iterator, Mapping, MutableMapping, Sequence
from contextlib import contextmanager
from copy import copy, deepcopy
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from swcraft_tools.editing import registry as reg
from swcraft_tools.editing.address import (
    Address,
    FieldStep,
    KeyStep,
    MemberStep,
    PathStep,
    identity_key,
    member_identity_of,
    member_indices,
    member_matches,
)
from swcraft_tools.editing.apply_state import (
    ApplyRun,
    Cursor,
    IdentityHistory,
    MembershipChange,
    element_address,
    prefix_address,
    step_below,
)
from swcraft_tools.editing.protocol import (
    REST_AS_HELD,
    ChangeOperation,
    CreateOperation,
    RemoveOperation,
    UpdateOperation,
    Violation,
)
from swcraft_tools.editing.read import publish_element
from swcraft_tools.editing.refusal_advice import (
    SAME_IDENTITY_TEXT,
    absent_object_text,
    create_field_advice,
    has_an_updatable_field,
    identity_fields,
    immutable_field_text,
    left_out_of_a_member,
    membership_text,
    omitted_collection_text,
    other_form_text,
    remove_field_advice,
    replacement_text,
    taken_text,
    tied_field_text,
    whole_value_text,
)
from swcraft_tools.element_identity import UUID_FIELD
from swcraft_tools.snapshot import ModelSnapshot

__all__ = [
    "IDENTITY_CONFLICT",
    "IMMUTABLE_FIELD",
    "SCHEMA_VIOLATION",
    "UNKNOWN_FIELD",
    "ApplyOutcome",
    "Inapplicable",
    "InapplicableOperation",
    "Refusal",
    "StagedModel",
    "TouchedElement",
    "apply_operations",
    "element_kind_of",
]

#: The four codes pass B can raise.
UNKNOWN_FIELD = "unknown-field"
IMMUTABLE_FIELD = "immutable-field"
IDENTITY_CONFLICT = "identity-conflict"
SCHEMA_VIOLATION = "schema-violation"


class Refusal(Exception):
    """One pass-B violation, raised out of the bind-and-apply of one operation.

    Raised so a refusal deep in a path need not be threaded back by hand.
    :func:`apply_operations` is the only handler: it records the violation and
    moves on to the next operation.
    """

    def __init__(self, error: str, message: str, address: Address) -> None:
        super().__init__(message)
        self.error = error
        self.address = address

    def as_violation(self) -> Violation:
        return Violation(error=self.error, message=str(self), addresses=(self.address,))


class Inapplicable(Exception):
    """The operation's address does not resolve *at this point in the order*.

    Deliberately **not** a :class:`Refusal`: whether this is
    ``partial-change-set`` or ``broken-reference`` depends on whether a *later*
    operation would have supplied the missing target, which is pass C's question.

    ``missing`` is the **shortest prefix of the address that is not there**: an
    ``update`` at ``{swc, Foo, [memory, {key: RAM}]}`` with no ``Foo`` misses at
    ``{swc, Foo}``, which a ``create`` of the element would supply. The client is
    told about the address it wrote.
    """

    def __init__(self, reason: str, message: str, address: Address, missing: Address) -> None:
        super().__init__(message)
        self.reason = reason
        self.address = address
        self.missing = missing


@dataclass(frozen=True)
class InapplicableOperation:
    """One operation pass B could not apply, kept in the order it was given."""

    position: int
    operation: ChangeOperation
    reason: str
    message: str
    missing: Address

    @property
    def address(self) -> Address:
        return self.operation.address


@dataclass(frozen=True)
class TouchedElement:
    """One element whose staged value **differs** from its baseline value.

    ``before is None`` is a created element and ``after is None`` a removed one;
    both present is a changed one. An element an operation named but did not
    move is not here.
    """

    layer: str
    identity: str
    before: Mapping[str, Any] | None
    after: Mapping[str, Any] | None


# ---------------------------------------------------------------------------
# The staged tree
# ---------------------------------------------------------------------------


@dataclass
class StagedModel:
    """The model being edited, in memory, in ``read``'s published vocabulary.

    ``elements`` is layer name -> the layer's elements in reader order, each a
    plain JSON-shaped dict with its placement values merged in as the declared
    fields they are published as. ``baseline`` is the untouched copy the
    :meth:`touched` comparison is made against.
    """

    registry: reg.Registry
    elements: dict[str, list[dict[str, Any]]]
    baseline: dict[str, dict[str, Any]] = field(repr=False, default_factory=dict)

    @classmethod
    def from_snapshot(cls, snapshot: ModelSnapshot, *, registry: reg.Registry | None = None) -> StagedModel:
        """Every element of *snapshot* published into a staged, mutable tree.

        The layers and their placement tables are read off
        :attr:`~swcraft_tools.snapshot.ModelSnapshot.state` by **layer name**,
        since a layer with no ``snapshotAttributes`` row has no attribute. A
        layer the state does not carry stages as an empty layer.
        """
        registry = reg.or_current(registry)
        elements: dict[str, list[dict[str, Any]]] = {}
        baseline: dict[str, dict[str, Any]] = {}
        state = snapshot.state
        for layer in registry.layers:
            placement_table: Mapping[str, Mapping[str, str]] = state.placement_of(layer.name)
            published: list[dict[str, Any]] = []
            for element in state[layer.name] if layer.name in state else ():
                identity = getattr(element, layer.identity_field, None)
                values = placement_table.get(identity) if isinstance(identity, str) else None
                published.append(publish_element(element, registry, placement=dict(values) if values else None))
            elements[layer.name] = published
            baseline[layer.name] = {item[layer.identity_field]: deepcopy(item) for item in published}
        return cls(registry=registry, elements=elements, baseline=baseline)

    def layer_of(self, address: Address) -> reg.LayerDescriptor:
        """The layer an address names.

        Raises:
            Refusal: ``unknown-field``. ``$defs/layerName`` is a pattern, so an
                undeclared layer is a well-formed envelope and a semantic
                rejection.
        """
        try:
            return self.registry.layer(address.layer)
        except KeyError:
            raise Refusal(
                UNKNOWN_FIELD,
                f"no layer '{address.layer}' is declared; the model has {list(self.registry.layer_names)}",
                address,
            ) from None

    def index_of(self, layer: reg.LayerDescriptor, identity: str | None) -> int | None:
        """The position of one element in its layer, or ``None``."""
        for position, element in enumerate(self.elements[layer.name]):
            if element.get(layer.identity_field) == identity:
                return position
        return None

    def get(self, layer: reg.LayerDescriptor, identity: str | None) -> dict[str, Any] | None:
        position = self.index_of(layer, identity)
        return None if position is None else self.elements[layer.name][position]

    def touched(self) -> tuple[TouchedElement, ...]:
        """Every element whose staged value differs from its baseline value.

        Canonical comparison (:func:`~swcraft_tools.editing.address.identity_key`),
        not ``==``: ``1`` equals ``1.0``, and ``True`` does not equal ``1``.
        """
        result: list[TouchedElement] = []
        for layer in self.registry.layers:
            before_by_identity = self.baseline[layer.name]
            seen: set[str] = set()
            for element in self.elements[layer.name]:
                identity = element[layer.identity_field]
                seen.add(identity)
                before = before_by_identity.get(identity)
                if before is None:
                    result.append(TouchedElement(layer.name, identity, None, deepcopy(element)))
                elif identity_key(before) != identity_key(element):
                    result.append(TouchedElement(layer.name, identity, before, deepcopy(element)))
            for identity, before in before_by_identity.items():
                if identity not in seen:
                    result.append(TouchedElement(layer.name, identity, before, None))
        return tuple(result)


# ---------------------------------------------------------------------------
# The result
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ApplyOutcome:
    """What pass B produced: a staged tree, its violations and its misses."""

    staged: StagedModel
    violations: tuple[Violation, ...] = ()
    inapplicable: tuple[InapplicableOperation, ...] = ()
    touched: tuple[TouchedElement, ...] = ()


def apply_operations(
    snapshot: ModelSnapshot,
    operations: Sequence[ChangeOperation],
    *,
    registry: reg.Registry | None = None,
) -> ApplyOutcome:
    """The outcome of binding and applying *operations* against *snapshot*, in the order given.

    Args:
        snapshot: the baseline model; read, never mutated.
        operations: the change set's operations, already parsed by pass A.
        registry: the model description to bind against.

    Returns:
        An :class:`ApplyOutcome`. ``violations`` is in **operation order**: the
        first is the ``errorResult``'s primary, the rest its ``additional``.
    """
    registry = reg.or_current(registry)
    staged = StagedModel.from_snapshot(snapshot, registry=registry)
    history = IdentityHistory()
    violations: list[Violation] = []
    inapplicable: list[InapplicableOperation] = []

    for position, operation in enumerate(operations):
        try:
            _apply_one(staged, operation, history, registry)
        except Refusal as refusal:
            violations.append(refusal.as_violation())
        except Inapplicable as miss:
            inapplicable.append(InapplicableOperation(position, operation, miss.reason, str(miss), miss.missing))

    return ApplyOutcome(
        staged=staged,
        violations=tuple(violations),
        inapplicable=tuple(inapplicable),
        touched=staged.touched(),
    )


# ---------------------------------------------------------------------------
# One operation
# ---------------------------------------------------------------------------


def _apply_one(
    staged: StagedModel,
    operation: ChangeOperation,
    history: IdentityHistory,
    registry: reg.Registry,
) -> None:
    address = operation.address
    layer = staged.layer_of(address)
    if not address.path:
        _apply_to_element(staged, layer, operation, history, registry)
        return
    _apply_inside_element(staged, layer, operation, history, registry)


# --- element-level create and remove ---------------------------------------


def _apply_to_element(
    staged: StagedModel,
    layer: reg.LayerDescriptor,
    operation: ChangeOperation,
    history: IdentityHistory,
    registry: reg.Registry,
) -> None:
    address = operation.address
    position = staged.index_of(layer, address.element)

    if isinstance(operation, CreateOperation):
        run = ApplyRun(address=address, history=history, registry=registry)
        if position is not None:
            another = f"create this one under another '{layer.identity_field}'"
            raise Refusal(IDENTITY_CONFLICT, taken_text(f"'{address.element}'", another, run), address)
        _refuse_same_identity(history, "create", address, exempt=False)
        element = _element_payload(layer, operation.value, run)
        history.record("create", address)
        staged.elements[layer.name].append(element)
        return

    if isinstance(operation, RemoveOperation):
        if position is None:
            raise Inapplicable(
                "no_such_element",
                f"layer '{layer.name}' holds no element '{address.element}'",
                address,
                element_address(address),
            )
        _refuse_same_identity(history, "remove", address, exempt=False)
        history.record("remove", address)
        del staged.elements[layer.name][position]
        return

    # Pass A already refuses this; a stated refusal because this module is also
    # called directly.
    raise Refusal(
        SCHEMA_VIOLATION,
        "an update names a field, a nested member or a map entry inside an element, never the element itself",
        address,
    )


def _refuse_same_identity(history: IdentityHistory, operation: str, address: Address, *, exempt: bool) -> None:
    """The refusal of the second half of a same-identity replacement.

    Args:
        history: what the change set has created and removed so far.
        operation: ``create`` or ``remove``. ``update`` never participates:
            it is a change *of* a thing, not a replacement of one.
        address: the address the operation names.
        exempt: the address names a member of a ``whole_value`` **list**,
            whose pair is one occurrence out and one in, not a replacement.

    Raises:
        Refusal: ``identity-conflict``.
    """
    if exempt:
        return
    opposite = history.times_removed if operation == "create" else history.times_created
    if opposite(address) > 0:
        raise Refusal(IDENTITY_CONFLICT, SAME_IDENTITY_TEXT[operation], address)


def _element_payload(layer: reg.LayerDescriptor, value: Any, run: ApplyRun) -> dict[str, Any]:
    """The complete declared payload of a created element, checked and validated."""
    address = run.address
    if not isinstance(value, Mapping):
        raise Refusal(
            SCHEMA_VIOLATION,
            f"a create at a '{layer.name}' element address carries the complete declared payload as an object, "
            f"not {type(value).__name__}",
            address,
        )
    _check_integer_lengths(value, address)
    kind = _kind_for_payload(layer.top_level_kinds, layer.discriminator, value, address, layer.name)
    _bind_payload(kind, value, address, run)

    declared = value.get(layer.identity_field)
    if declared != address.element:
        raise Refusal(
            SCHEMA_VIOLATION,
            f"the payload's {layer.identity_field} is {declared!r} while the address names "
            f"'{address.element}'; a create states one identity, in both places",
            address,
        )
    return _validated_element(kind, dict(value), address, run.registry)


# --- everything inside an element ------------------------------------------


def _apply_inside_element(
    staged: StagedModel,
    layer: reg.LayerDescriptor,
    operation: ChangeOperation,
    history: IdentityHistory,
    registry: reg.Registry,
) -> None:
    address = operation.address
    position = staged.index_of(layer, address.element)
    if position is None:
        raise Inapplicable(
            "no_such_element",
            f"layer '{layer.name}' holds no element '{address.element}'",
            address,
            element_address(address),
        )

    # The element and each container the path descends through are copied, the rest shared: an operation changes
    # only the container its last step is taken from, so a refusal halfway leaves the staged tree as it was, and
    # the validated element installed is published afresh and shares nothing with it.
    element = copy(staged.elements[layer.name][position])
    kind = _kind_for_payload(layer.top_level_kinds, layer.discriminator, element, address, layer.name)
    cursor = Cursor(value=element, kind=kind)
    for index, step in enumerate(address.path[:-1]):
        cursor = _descend(cursor, step, address, index, registry)

    last = address.path[-1]
    run = ApplyRun(address=address, history=history, registry=registry)
    replaced: tuple[Any, ...] = ()
    if not isinstance(operation, RemoveOperation):
        _check_sent_value(operation)
    if isinstance(operation, UpdateOperation):
        replaced = _update_at(cursor, last, operation.value, run)
    elif isinstance(operation, CreateOperation):
        _create_at(cursor, last, operation.value, run)
    else:
        _remove_at(cursor, last, run)

    with _sent_again(*replaced):
        try:
            staged.elements[layer.name][position] = _validated_element(kind, element, address, registry)
        except Refusal as refusal:
            tied = tied_field_text(address.path) if isinstance(operation, UpdateOperation) and not replaced else ""
            if not tied or not _is_a_rule_between_fields(refusal, last):
                raise
            raise Refusal(refusal.error, f"{refusal}; {tied}", refusal.address) from refusal


@contextmanager
def _sent_again(*replaced: Any) -> Iterator[None]:
    """Binds or validates the value an ``update`` sent in place of the values *replaced*.

    After a refusal of it the client corrects that one thing and sends the value again. Where a value replaced has
    fields, those the client did not state would be cleared then, so the refusal asks for them.
    """
    try:
        yield
    except Refusal as refusal:
        if REST_AS_HELD in str(refusal) or not any(isinstance(value, Mapping) for value in replaced):
            raise
        raise Refusal(refusal.error, f"{refusal}; {REST_AS_HELD}", refusal.address) from refusal


def _check_sent_value(operation: CreateOperation | UpdateOperation) -> None:
    """Refuse a value no text can carry before it is bound, since the refusals of the binding name what was sent.

    Answered at the element's field the path starts with, as for a whole element. An ``init`` is left to its rule.
    """
    address, value = operation.address, operation.value
    first = address.path[0]
    if not isinstance(first, FieldStep) or FieldStep("init") in address.path:
        return
    sent = value if isinstance(value, list) else [value]
    with _sent_again(*(sent if isinstance(operation, UpdateOperation) else ())):
        _check_integer_lengths({first.field: value}, address)


def _is_a_rule_between_fields(refusal: Refusal, step: PathStep) -> bool:
    """Whether a class refused the field at *step* not for its own value but beside another's, in its own words."""
    error = refusal.__cause__
    return (
        isinstance(error, ValidationError)
        and isinstance(step, FieldStep)
        and step.field not in error.errors()[0].get("loc", ())
    )


def _descend(
    cursor: Cursor,
    step: PathStep,
    address: Address,
    index: int,
    registry: reg.Registry,
) -> Cursor:
    """One intermediate step of the path, or the reason it cannot be taken."""
    if isinstance(step, FieldStep):
        descriptor = _field_descriptor(cursor, step, address)
        value = _owned(cursor.value, descriptor.name) if isinstance(cursor.value, Mapping) else None
        absent_at = index if value is None and cursor.absent_at is None else cursor.absent_at
        return Cursor(
            value=value,
            kind=_kind_after_field(descriptor, registry),
            collection=descriptor.collection,
            whole_value_at=cursor.whole_value_at,
            absent_at=absent_at,
        )

    if isinstance(step, MemberStep):
        collection = _list_collection(cursor, address, index)
        matches = member_indices(cursor.value, collection, step.member)
        if not matches:
            raise Inapplicable(
                "no_such_member",
                f"path step {index} names a collection member that is not there",
                address,
                prefix_address(address, index),
            )
        member = _owned(cursor.value, matches[0])
        whole_value_at = cursor.whole_value_at
        if whole_value_at is None and collection.member_identity == "whole_value":
            whole_value_at = index
        return Cursor(
            value=member,
            kind=_member_kind(collection, member, address, registry),
            member_of=collection,
            whole_value_at=whole_value_at,
        )

    _require_map_collection(cursor, address, index)
    if not isinstance(cursor.value, Mapping) or step.key not in cursor.value:
        raise Inapplicable(
            "no_such_key",
            f"the map holds no key '{step.key}'",
            address,
            prefix_address(address, index),
        )
    return Cursor(value=_owned(cursor.value, step.key))


def _owned(container: Any, key: Any) -> Any:
    """Return the value *container* holds at *key*, a copy of it put in its place when it is a container itself.

    *container* is a copy already; a held key absent from a mapping is ``None``, and nothing is added.
    """
    if isinstance(container, Mapping) and key not in container:
        return None
    value = container[key]
    if isinstance(value, (MutableMapping, list)):
        value = copy(value)
        container[key] = value
    return value


# --- the last step, per verb ----------------------------------------------


def _update_at(cursor: Cursor, step: PathStep, value: Any, run: ApplyRun) -> tuple[Any, ...]:
    """The replacement of the value at the last step, the replacement bound first.

    Returns the member or the object replaced, or each entry of the collection; nothing for a plain field.

    An ``update``'s replacement is a client payload like a ``create``'s, so it is
    bound too; which check applies is the registry's answer at the addressed
    position, never the verb. A field inside an optional object the element does
    not hold is refused: the object has to be given first. An update of the immutable ``uuid`` is applied and
    judged by the identity pass, which alone sees whether a held value is shared.
    """
    address, registry = run.address, run.registry
    if isinstance(step, FieldStep):
        descriptor = _field_descriptor(cursor, step, address)
        if cursor.absent_at is not None:
            text = (
                f"leave this update out: '{descriptor.name}' holds nothing here"
                if value is None
                else absent_object_text(descriptor.name, address.path, cursor.absent_at)
            )
            raise Refusal(SCHEMA_VIOLATION, text, address)
        if descriptor.immutable and descriptor.name != UUID_FIELD:
            raise Refusal(IMMUTABLE_FIELD, immutable_field_text(cursor, descriptor.name, run), address)
        before = cursor.value.get(descriptor.name) if isinstance(cursor.value, Mapping) else None
        replaced: tuple[Any, ...] = ()
        if descriptor.collection is not None:
            replaced = tuple(before.values() if isinstance(before, Mapping) else before or ())
            exchange = other_form_text(cursor, descriptor.name, run) if before is None and value else ""
            if exchange and isinstance(value, list):
                _bind_collection(descriptor.collection, value, address, run)
                raise Refusal(SCHEMA_VIOLATION, exchange, address)
            with _sent_again(*replaced):
                _bind_collection(descriptor.collection, value, address, run, before=before)
        elif descriptor.element_kind is not None:
            replaced = (before,)
            with _sent_again(*replaced):
                _bind_payload(registry.element_kind(descriptor.element_kind), value, address, run, before=before)
        cursor.value[descriptor.name] = deepcopy(value)
        return replaced

    if isinstance(step, MemberStep):
        collection = _list_collection(cursor, address, len(address.path) - 1)
        matches = member_indices(cursor.value, collection, step.member)
        if not matches:
            raise Inapplicable("no_such_member", "the collection holds no such member", address, address)
        if collection.member_identity == "whole_value":
            outermost = len(address.path) - 1 if cursor.whole_value_at is None else cursor.whole_value_at
            raise Refusal(IMMUTABLE_FIELD, whole_value_text("change this member", address, outermost), address)
        held = cursor.value[matches[0]]
        if not member_matches(value, collection, step.member):
            kind = _member_kind(collection, held, address, registry)
            raise Refusal(IMMUTABLE_FIELD, replacement_text(collection, kind, held, value, run), address)
        # The replaced member is the baseline for everything inside it, so the
        # membership rule reaches `[runnables, {member: R}, events]` too.
        with _sent_again(held):
            _refuse_unknown_member_keys(collection, value, address, run, before=held)
        cursor.value[matches[0]] = deepcopy(value)
        return (held,)

    _require_map_collection(cursor, address, len(address.path) - 1)
    if not isinstance(cursor.value, MutableMapping) or step.key not in cursor.value:
        # `update` only at a held key: an absent one is pass C's
        # `broken-reference`, never a silent create.
        raise Inapplicable("no_such_key", f"the map holds no key '{step.key}'", address, address)
    assert cursor.collection is not None
    held = cursor.value[step.key]
    with _sent_again(held):
        _refuse_unknown_member_keys(cursor.collection, value, address, run, before=held)
    cursor.value[step.key] = deepcopy(value)
    return (held,)


def _field_verb_text(cursor: Cursor, step: FieldStep, run: ApplyRun, verb: str) -> str:
    """The refusal of a ``create`` or a ``remove`` whose last step is a field: what reaches the field, then the rule."""
    rule = f"a {verb} names an element, a collection member or a map entry, never a field"
    try:
        descriptor = _field_descriptor(cursor, step, run.address)
    except Refusal as undeclared:
        return f"correct the address: {undeclared}; {rule}"
    advice = create_field_advice if verb == "create" else remove_field_advice
    return f"{advice(cursor, descriptor, run)}; {rule}"


def _create_at(cursor: Cursor, step: PathStep, value: Any, run: ApplyRun) -> None:
    address, history = run.address, run.history
    if isinstance(step, FieldStep):
        raise Refusal(SCHEMA_VIOLATION, _field_verb_text(cursor, step, run, "create"), address)

    if isinstance(step, MemberStep):
        collection = _list_collection(cursor, address, len(address.path) - 1)
        if not isinstance(cursor.value, list):
            raise Refusal(SCHEMA_VIOLATION, "the addressed collection is not a list", address)
        if cursor.whole_value_at is not None:
            text = whole_value_text("add this member", address, cursor.whole_value_at)
            raise Refusal(IMMUTABLE_FIELD, text, address)
        multiset = collection.member_identity == "whole_value"
        matches = [] if multiset else member_indices(cursor.value, collection, step.member)
        if matches:
            kind = _member_kind(collection, cursor.value[matches[0]], address, run.registry)
            updatable = has_an_updatable_field(kind, identity_fields(collection))
            text = taken_text("this member", "create another one at its own identity", run, updatable=updatable)
            raise Refusal(IDENTITY_CONFLICT, text, address)
        _refuse_same_identity(history, "create", address, exempt=multiset)
        if not member_matches(value, collection, step.member):
            raise Refusal(
                SCHEMA_VIOLATION,
                "the member address and the payload denote different members; a create states one identity, in "
                "both places",
                address,
            )
        _refuse_unknown_member_keys(collection, value, address, run)
        history.record("create", address)
        # Appended: an address has no position. Where order carries meaning, pass
        # D checks it over the staged result.
        cursor.value.append(deepcopy(value))
        return

    _require_map_collection(cursor, address, len(address.path) - 1)
    if not isinstance(cursor.value, MutableMapping):
        raise Refusal(SCHEMA_VIOLATION, "the addressed collection is not a map", address)
    if step.key in cursor.value:
        text = taken_text(f"the value at the key '{step.key}'", "create this one at another key", run)
        raise Refusal(IDENTITY_CONFLICT, text, address)
    _refuse_same_identity(history, "create", address, exempt=False)
    assert cursor.collection is not None  # `_require_map_collection` established it
    _refuse_unknown_member_keys(cursor.collection, value, address, run)
    history.record("create", address)
    cursor.value[step.key] = deepcopy(value)


def _remove_at(cursor: Cursor, step: PathStep, run: ApplyRun) -> None:
    address, history = run.address, run.history
    if isinstance(step, FieldStep):
        raise Refusal(SCHEMA_VIOLATION, _field_verb_text(cursor, step, run, "remove"), address)

    if isinstance(step, MemberStep):
        collection = _list_collection(cursor, address, len(address.path) - 1)
        matches = member_indices(cursor.value, collection, step.member)
        if not matches:
            raise Inapplicable("no_such_member", "the collection holds no such member", address, address)
        if cursor.whole_value_at is not None:
            text = whole_value_text("drop this member", address, cursor.whole_value_at)
            raise Refusal(IMMUTABLE_FIELD, text, address)
        multiset = collection.member_identity == "whole_value"
        _refuse_same_identity(history, "remove", address, exempt=multiset)
        history.record("remove", address)
        # One occurrence, never all of them: a `whole_value` list is a multiset,
        # so clearing a value recorded twice takes two removes.
        del cursor.value[matches[0]]
        return

    _require_map_collection(cursor, address, len(address.path) - 1)
    if not isinstance(cursor.value, MutableMapping) or step.key not in cursor.value:
        raise Inapplicable("no_such_key", f"the map holds no key '{step.key}'", address, address)
    _refuse_same_identity(history, "remove", address, exempt=False)
    history.record("remove", address)
    del cursor.value[step.key]


# ---------------------------------------------------------------------------
# Registry lookups, each with the code its failure carries
# ---------------------------------------------------------------------------


def _field_descriptor(cursor: Cursor, step: FieldStep, address: Address) -> reg.FieldDescriptor:
    if cursor.kind is None:
        raise Refusal(
            UNKNOWN_FIELD,
            f"nothing at this point of the address declares a field '{step.field}'",
            address,
        )
    descriptor = cursor.kind.get_field(step.field)
    if descriptor is None:
        raise Refusal(
            UNKNOWN_FIELD,
            f"element kind '{cursor.kind.kind}' declares no field '{step.field}'; it declares "
            f"{list(cursor.kind.field_names)}",
            address,
        )
    return descriptor


def _kind_after_field(descriptor: reg.FieldDescriptor, registry: reg.Registry) -> reg.ElementKindDescriptor | None:
    """The element kind the cursor stands on after a field step, if any.

    A collection field leaves the cursor on the *collection*, which is not a
    kind; a single object-typed field (``connector.from``) leaves it on the
    nested kind; anything else on a scalar.
    """
    if descriptor.collection is not None or descriptor.element_kind is None:
        return None
    return registry.element_kind(descriptor.element_kind)


def _member_kind(
    collection: reg.CollectionDescriptor,
    member: Any,
    address: Address,
    registry: reg.Registry,
) -> reg.ElementKindDescriptor | None:
    if not collection.member_kinds:
        return None
    kinds = tuple(registry.element_kind(name) for name in collection.member_kinds)
    return _kind_for_payload(kinds, collection.discriminator_field, member, address, "the collection member")


def _list_collection(cursor: Cursor, address: Address, index: int) -> reg.CollectionDescriptor:
    if cursor.collection is None or cursor.collection.kind != "list":
        raise Refusal(
            SCHEMA_VIOLATION,
            f"path step {index} is a member step, which needs a list collection above it; a map entry is "
            "addressed by its key, because a key is unique by construction",
            address,
        )
    return cursor.collection


def _require_map_collection(cursor: Cursor, address: Address, index: int) -> None:
    if cursor.collection is None or cursor.collection.kind != "map":
        raise Refusal(
            SCHEMA_VIOLATION,
            f"path step {index} is a key step, which needs a map collection above it",
            address,
        )


def element_kind_of(
    layer: reg.LayerDescriptor,
    element: Mapping[str, Any],
    *,
    registry: reg.Registry | None = None,
) -> reg.ElementKindDescriptor:
    """Which of *layer*'s top-level kinds a published element is.

    Raises:
        Refusal: the element names no declared kind (unreachable for an accepted
            or published element).
    """
    registry = reg.or_current(registry)
    return _kind_for_payload(
        layer.top_level_kinds,
        layer.discriminator,
        element,
        Address(layer=layer.name),
        layer.name,
    )


def _kind_for_payload(
    kinds: Sequence[reg.ElementKindDescriptor],
    discriminator: str | None,
    payload: Any,
    address: Address,
    what: str,
) -> reg.ElementKindDescriptor:
    """Which of a layer's (or a collection's) kinds a payload is.

    Matched against the discriminator field's declared ``enum`` (its ``Literal``
    members), **not** the kind name: the two coincide for layers but not for a
    collection (``Runnable.events``' kind ``timing_event`` has the literal
    ``timing``).
    """
    if len(kinds) == 1:
        return kinds[0]
    if not kinds:  # pragma: no cover - every layer declares at least one kind
        raise Refusal(SCHEMA_VIOLATION, f"{what} declares no element kind", address)
    if discriminator is None:  # pragma: no cover - a multi-kind union always has one
        raise Refusal(SCHEMA_VIOLATION, f"{what} has several kinds and no discriminator", address)
    admitted = {kind.kind: reg.discriminator_values(kind, discriminator) for kind in kinds}
    if not isinstance(payload, Mapping) or discriminator not in payload:
        raise Refusal(
            SCHEMA_VIOLATION,
            f"{what} is discriminated by '{discriminator}', which the payload does not carry; its members are "
            f"{sorted(value for values in admitted.values() for value in values)}",
            address,
        )
    kind = reg.kind_among(tuple(kinds), discriminator, payload)
    if kind is not None:
        return kind
    raise Refusal(
        SCHEMA_VIOLATION,
        f"'{payload[discriminator]}' is not one of {what}'s declared {discriminator} values "
        f"{sorted(value for values in admitted.values() for value in values)}",
        address,
    )


def _refuse_unknown_keys(
    kind: reg.ElementKindDescriptor,
    payload: Mapping[str, Any],
    address: Address,
    registry: reg.Registry,
) -> None:
    """A payload key the registry does not declare is ``unknown-field``.

    Pydantic ignores an extra key, so the client would be told a dropped field
    succeeded. Reported at the field's own address, which the client has to fix.
    """
    declared = set(registry.all_fields(kind.kind))
    unknown = sorted(set(payload) - declared)
    if unknown:
        raise Refusal(
            UNKNOWN_FIELD,
            f"element kind '{kind.kind}' declares no field {unknown[0]!r}; it declares {sorted(declared)}",
            Address(layer=address.layer, element=address.element, path=(*address.path, FieldStep(unknown[0]))),
        )


#: "No baseline at this position, so no membership rule applies": what a
#: ``create``'s payload and an added member carry. Distinct from ``None``, a
#: baseline holding nothing, where filling the collection IS a membership change.
_UNTRACKED: Any = object()


def _refuse_unknown_member_keys(
    collection: reg.CollectionDescriptor,
    value: Any,
    address: Address,
    run: ApplyRun,
    *,
    before: Any = _UNTRACKED,
) -> None:
    """The same check for one collection member — created, or replacing one — whose kind is known.

    *before* is the member this value replaces, or :data:`_UNTRACKED` for a
    created one.
    """
    if not collection.member_kinds or not isinstance(value, Mapping):
        return
    kind = _member_kind(collection, value, address, run.registry)
    if kind is not None:
        _bind_payload(kind, value, address, run, before=before)


def _bind_payload(
    kind: reg.ElementKindDescriptor,
    payload: Any,
    at: Address,
    run: ApplyRun,
    *,
    before: Any = _UNTRACKED,
) -> None:
    """The binding of one object-shaped payload against *kind*, all the way down.

    Every verb's payload goes through here: a payload position left unbound is a
    key the client wrote, the engine dropped, and the response called a success.
    *at* is the payload's own address, so a refusal names the field where the
    client wrote it. The recursion follows the payload and needs no visited set.

    *before* is the value this payload replaces, or :data:`_UNTRACKED` (a
    ``create``). It travels down beside the payload so
    :func:`_refuse_membership_change` applies at **every** depth of a replacement.
    A non-object payload is left to :func:`_validated_element`.
    """
    if not isinstance(payload, Mapping):
        return
    _refuse_unknown_keys(kind, payload, at, run.registry)
    for descriptor in kind.fields:
        field_at = Address(layer=at.layer, element=at.element, path=(*at.path, FieldStep(descriptor.name)))
        field_before = _field_before(before, descriptor.name)
        if descriptor.name not in payload:
            _bind_omitted_collection(kind, descriptor, field_at, run, before=field_before)
            continue
        value = payload[descriptor.name]
        if descriptor.collection is not None:
            _bind_collection(descriptor.collection, value, field_at, run, before=field_before)
        elif descriptor.element_kind is not None:
            nested = run.registry.element_kind(descriptor.element_kind)
            _bind_payload(nested, value, field_at, run, before=field_before)


def _bind_omitted_collection(
    kind: reg.ElementKindDescriptor,
    descriptor: reg.FieldDescriptor,
    field_at: Address,
    run: ApplyRun,
    *,
    before: Any,
) -> None:
    """The membership rule held over a collection the replacement simply **omits**.

    Re-validation installs an omitted field's **declared default** (``[]`` for
    ``Runnable.events``), so omitting it is held like writing that default. The way on
    is another: who leaves a field out asked for no change of it, so no remove is advised.
    """
    if descriptor.collection is None or before is _UNTRACKED:
        return
    info = kind.model.model_fields.get(descriptor.name)
    if info is None or info.is_required():
        return
    installed = _as_published(info.get_default(call_default_factory=True))
    try:
        _bind_collection(descriptor.collection, installed, field_at, run, before=before)
    except Refusal as change:
        raise Refusal(change.error, omitted_collection_text(field_at, descriptor.name), field_at) from change


def _as_published(value: Any) -> Any:
    """A declared default in the vocabulary the staged tree speaks.

    A default may hold models, while the membership rule compares JSON-shaped
    values.
    """
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Mapping):
        return {key: _as_published(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_as_published(item) for item in value]
    return value


def _field_before(before: Any, name: str) -> Any:
    """The baseline value of one field of *before*, or :data:`_UNTRACKED`.

    An untracked parent stays untracked; a tracked non-object parent tracks its
    fields as ``None``, as for an absent key.
    """
    if before is _UNTRACKED:
        return _UNTRACKED
    return before.get(name) if isinstance(before, Mapping) else None


def _bind_collection(
    collection: reg.CollectionDescriptor,
    value: Any,
    at: Address,
    run: ApplyRun,
    *,
    before: Any = _UNTRACKED,
) -> None:
    """The binding of every member of a whole collection payload, its membership held.

    *at* is the collection field's address. A replacement that is both malformed
    and a membership change is reported as malformed.
    """
    _bind_collection_members(collection, value, at, run, before)
    if before is not _UNTRACKED:
        _refuse_membership_change(collection, before, value, at, run)


def _bind_collection_members(
    collection: reg.CollectionDescriptor,
    value: Any,
    at: Address,
    run: ApplyRun,
    before: Any,
) -> None:
    """The binding of each member of a collection payload against the member it replaces."""
    if not collection.member_kinds:
        return
    if collection.kind == "list":
        if not isinstance(value, list):
            return
        paired = _members_by_identity(before, collection)
        for member in value:
            if not isinstance(member, Mapping):
                continue
            identity = member_identity_of(member, collection)
            member_at = at if identity is None else step_below(at, MemberStep(identity))
            kind = _member_kind(collection, member, member_at, run.registry)
            if kind is not None:
                _bind_payload(kind, member, member_at, run, before=paired.get(identity_key(identity), _UNTRACKED))
        return
    if not isinstance(value, Mapping):
        return
    entries = before if isinstance(before, Mapping) else {}
    for key, member in value.items():
        if not isinstance(member, Mapping):
            continue
        entry_at = step_below(at, KeyStep(key)) if isinstance(key, str) else at
        kind = _member_kind(collection, member, entry_at, run.registry)
        if kind is not None:
            _bind_payload(kind, member, entry_at, run, before=entries.get(key, _UNTRACKED))


def _members_by_identity(before: Any, collection: reg.CollectionDescriptor) -> dict[Any, Any]:
    """The baseline members of a list collection, keyed by canonical identity.

    Empty without a baseline: every member is then :data:`_UNTRACKED`, and the
    membership rule reports the addition.
    """
    if not isinstance(before, list):
        return {}
    paired: dict[Any, Any] = {}
    for member in before:
        paired.setdefault(identity_key(member_identity_of(member, collection)), member)
    return paired


def _membership_change(collection: reg.CollectionDescriptor, before: Any, after: Any) -> MembershipChange | None:
    """How *after* changes which entries *before* holds, or ``None`` where it does not or is no such collection.

    **A list is compared as a multiset, a map by its keys alone**: comparing a map's values would refuse
    ``{"RAM": 2048} -> {"RAM": 4096}``, a change of content.
    """
    if not isinstance(after, list if collection.kind == "list" else Mapping):
        return None
    gone, arrived = Counter(_entry_keys(collection, before)), Counter(_entry_keys(collection, after))
    arriving, leaving = arrived - gone, gone - arrived
    if not arriving and not leaving:
        return None
    twice_is_two = _holds_equal_members(collection)
    return MembershipChange(
        added=_entry_steps(
            collection, after, arriving if twice_is_two else Counter(key for key in arriving if key not in gone)
        ),
        removed=_entry_steps(collection, before, leaving),
        repeated=not twice_is_two and any(arrived[key] > 1 for key in arriving),
        code=IMMUTABLE_FIELD if arriving and leaving else SCHEMA_VIOLATION,
    )


def _entry_keys(collection: reg.CollectionDescriptor, value: Any) -> list[Any]:
    """What tells the entries of *value* apart: a list member's canonical identity, a map's key."""
    if collection.kind == "map":
        return list(value) if isinstance(value, Mapping) else []
    members = value if isinstance(value, list) else []
    return [identity_key(member_identity_of(member, collection)) for member in members]


def _entry_steps(collection: reg.CollectionDescriptor, value: Any, counts: Counter[Any]) -> list[PathStep]:
    """The path step of each entry of *value* whose key *counts* holds, as often as it says."""
    if not counts:
        return []
    if collection.kind == "map":
        return [KeyStep(key) for key in sorted(counts)]
    steps: list[PathStep] = []
    left = Counter(counts)
    for key, member in zip(_entry_keys(collection, value), value, strict=True):
        if left[key] > 0:
            left[key] -= 1
            steps.append(MemberStep(member_identity_of(member, collection)))
    return steps


def _refuse_membership_change(
    collection: reg.CollectionDescriptor,
    before: Any,
    after: Any,
    at: Address,
    run: ApplyRun,
) -> None:
    """An ``update`` of a whole collection preserves its member identities.

    The whole-collection ``update`` is the reordering primitive (an address has
    no position), and a member's identity is immutable with no rename path, so
    only a reorder and per-member content changes are allowed. Otherwise
    it would be a second, unchecked membership channel beside the ``create`` and the ``remove`` at the member's own
    address, where the ``identity-conflict``, multiset and same-identity checks live.

    A non-list/non-map replacement is left to :func:`_validated_element`.
    """
    change = _membership_change(collection, before, after)
    if change is None:
        return
    left_out = left_out_of_a_member(collection, before, after) if change.code == IMMUTABLE_FIELD else []
    raise Refusal(change.code, membership_text(collection, change, left_out, at, run), at)


def _holds_equal_members(collection: reg.CollectionDescriptor) -> bool:
    """Whether the list may hold two equal members: a ``whole_value`` list of objects, such as a runnable's events.

    A ``whole_value`` list of plain strings may not, although this pass accepts a repeat in some of them: the
    element's own validation or a model rule refuses it.
    """
    return collection.member_identity == "whole_value" and bool(collection.member_kinds)


def _validated_element(
    kind: reg.ElementKindDescriptor,
    element: Mapping[str, Any],
    address: Address,
    registry: reg.Registry,
) -> dict[str, Any]:
    """A whole element re-validated through its own Pydantic class, and re-published.

    The only source of ``schema-violation``. Placement values are checked and then
    stripped; the **validated** value is re-published (``"1536"`` becomes ``1536``).
    """
    _check_path_values(kind, element, address, registry)
    _check_integer_lengths(element, address)
    names = _placement_names(kind)
    payload = {name: value for name, value in element.items() if name not in names}
    try:
        validated = kind.model.model_validate(payload)
    except ValidationError as error:
        raise Refusal(SCHEMA_VIOLATION, _first_error(error, kind), address) from error
    placement = {name: element[name] for name in names}
    published = publish_element(validated, registry, placement=placement or None)
    assert isinstance(published, dict)  # a declared element kind always publishes an object
    return published


def _check_path_values(
    kind: reg.ElementKindDescriptor,
    element: Mapping[str, Any],
    address: Address,
    registry: reg.Registry,
) -> None:
    """The identity and every placement value are present and are legal path segments.

    The two client values that reach a path component, refused by the
    registry's own composition guards at bind time, each at its own address, as
    a ``schema-violation`` rather than an uncaught ``PathSegmentError`` during
    materialization. ``$defs/identity`` does not refuse an embedded ``..``
    (``a..b``); the guard is stricter. A placement field is always required, so
    an omitted one is refused here too.

    The identity asks :meth:`~swcraft_tools.editing.registry.Registry.identity_refusal`,
    not the bare segment question, because the layer's ``file_suffix`` is
    appended afterwards: ``A.`` composes ``A..yaml``, which the writer refuses.
    """
    if address.element is not None:
        refused = registry.identity_refusal(address.layer, address.element)
        if refused is not None:
            # No path: the identity is not a field, it is what the element IS.
            raise Refusal(SCHEMA_VIOLATION, refused, Address(layer=address.layer, element=address.element))
    for descriptor in kind.fields:
        if not descriptor.placement:
            continue
        at = Address(layer=address.layer, element=address.element, path=(FieldStep(descriptor.name),))
        if descriptor.name not in element:
            raise Refusal(
                SCHEMA_VIOLATION,
                f"'{descriptor.name}' is placement metadata and is required: an element of layer "
                f"'{address.layer}' states where it lives, and the protocol has no relocation primitive that "
                "could supply it later",
                at,
            )
        refusal = reg.segment_refusal(element[descriptor.name], f"{address.layer} {descriptor.name}", directory=True)
        if refusal is not None:
            raise Refusal(SCHEMA_VIOLATION, refusal, at)


def _check_integer_lengths(element: Mapping[str, Any], address: Address) -> None:
    """Refuse a field holding, at any depth, an integer longer than the interpreter converts to text.

    The model's YAML and every protocol response spell an integer in decimal, so such a value could be neither
    written nor answered; it is refused at the field that holds it. No bound when the limit is switched off. An
    ``init`` value is left to ``rule:interface.init-unwritable-integer``, which pass D answers in the rule's code.
    """
    digits = sys.get_int_max_str_digits()
    if digits == 0:
        return
    bound = 10**digits
    for name, value in element.items():
        if _holds_integer_from(value, bound):
            raise Refusal(
                SCHEMA_VIOLATION,
                f"'{name}' holds an integer of more than {digits} digits, which the model's YAML and the "
                "protocol's answers cannot carry as text",
                Address(layer=address.layer, element=address.element, path=(FieldStep(name),)),
            )


def _holds_integer_from(value: Any, bound: int) -> bool:
    if isinstance(value, int) and not isinstance(value, bool):
        return abs(value) >= bound
    if isinstance(value, Mapping):
        return any(_holds_integer_from(item, bound) for key, item in value.items() if key != "init")
    if isinstance(value, (list, tuple)):
        return any(_holds_integer_from(item, bound) for item in value)
    return False


def _placement_names(kind: reg.ElementKindDescriptor) -> frozenset[str]:
    return frozenset(descriptor.name for descriptor in kind.fields if descriptor.placement)


def _first_error(error: ValidationError, kind: reg.ElementKindDescriptor) -> str:
    """One readable sentence out of a Pydantic error. The text is not contract."""
    first = error.errors()[0]
    location = ".".join(str(part) for part in first.get("loc", ())) or kind.kind
    return f"{kind.kind}.{location}: {first.get('msg', 'is not valid')}"
