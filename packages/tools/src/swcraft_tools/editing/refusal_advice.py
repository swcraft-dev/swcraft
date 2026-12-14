"""The words of pass B's refusals: the next action first, then the rule.

:mod:`~swcraft_tools.editing.apply` decides that an operation is refused, and with which code; the functions here only
say what the client sends instead, read off the registry, the identity history and the value held.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from pydantic import ValidationError

from swcraft_tools.editing import registry as reg
from swcraft_tools.editing.address import Address, FieldStep, KeyStep, MemberStep, PathStep, values_equal
from swcraft_tools.editing.apply_state import (
    ApplyRun,
    Cursor,
    MembershipChange,
    element_address,
    prefix_address,
    step_below,
)
from swcraft_tools.editing.protocol import EARLIER_CHANGES, REST_AS_HELD
from swcraft_tools.element_identity import UUID_FIELD

__all__ = [
    "REST_OF_THE_CREATE",
    "SAME_IDENTITY_TEXT",
    "absent_object_text",
    "create_field_advice",
    "has_an_updatable_field",
    "identity_fields",
    "immutable_field_text",
    "left_out_of_a_member",
    "membership_text",
    "omitted_collection_text",
    "other_form_text",
    "remove_field_advice",
    "replacement_text",
    "taken_text",
    "tied_field_text",
    "whole_value_text",
]

_SAME_IDENTITY_RULE = (
    "a remove and a create at one identity are refused in either order, because no delta entry says 'the same thing, "
    "elsewhere or differently identified' and the review would show something other than what was asked for"
)

#: What no operation changes although an element's other fields are updated in place.
_NEVER_CHANGED = "a component's `group` and an element's `kind` change in no change set"

#: The refusal of the second half of a same-identity replacement, by that half's verb. A ``create`` comes second only
#: where the model, or the payload of an element this change set created, held the identity; a ``remove`` only where an
#: operation of the change set created it.
SAME_IDENTITY_TEXT = {
    "create": (
        f"leave both operations out, and update what changes ({_NEVER_CHANGED}); {REST_AS_HELD}; "
        "to change an identity, this one or that of a list entry inside it "
        "(an event's is its whole value), create a copy at the new one, then remove the old one, because a list that "
        "must not be empty refuses a remove that comes first, and repoint every reference in the same change set: this "
        f"change set already removed the same identity, and {_SAME_IDENTITY_RULE}"
    ),
    "remove": (
        "to have nothing there, leave out every operation on this identity, its create included; to keep what is "
        f"created there, leave out this remove: this change set itself created it, and {_SAME_IDENTITY_RULE}"
    ),
}


def identity_fields(collection: reg.CollectionDescriptor) -> tuple[str, ...]:
    """The fields that make up one member's identity: the one field, the composite tuple, or none."""
    if collection.member_identity == "field":
        return (collection.identity_field,) if collection.identity_field else ()
    if collection.member_identity == "composite":
        return collection.identity_fields
    return ()


# What an `immutable-field` refusal says. Agents read these sentences and may stop at the explanation, so each
# opens with the next action where one exists. They may also follow it with the value they just sent, so an action
# that would clear, remove or cancel more than was asked says so or names what keeps it; where an update is to be sent
# again, `REST_AS_HELD` does (`apply.py` adds it to a refusal of the value itself). An advised pair is a create,
# then a remove: the element is validated after each operation, and a list that must not be empty refuses the remove
# when it comes first.

#: Said wherever what an operation changes is moved into an earlier ``create``, whose value the client would else
#: replace by the later, shorter one.
REST_OF_THE_CREATE = "every other field and entry of that create kept"


def _in_its_create_text(name: str, what: str) -> str:
    """The way on for the identity field *name* of *what* that this change set itself created: its remove is refused.

    For the identity alone: any other value moved into the ``create`` would stand before the updates that follow it.
    """
    return (
        f"state the new '{name}' in the create of {what}, which is in this change set, at its address, in its value "
        f"and in every reference to it, with {REST_OF_THE_CREATE}, and leave this operation out"
    )


def immutable_field_text(cursor: Cursor, name: str, run: ApplyRun) -> str:
    """The refusal of an ``update`` at the immutable field *name*, the last step of the address."""
    address = run.address
    if cursor.whole_value_at is not None:
        return whole_value_text(f"change '{name}'", address, cursor.whole_value_at)
    if cursor.member_of is not None and name in identity_fields(cursor.member_of):
        advice = (
            _in_its_create_text(name, "this member")
            if run.history.has_created(prefix_address(address, len(address.path) - 2))
            else f"create a copy of this member at the new identity, {EARLIER_CHANGES}, and remove this one, in one "
            "change set that also repoints any reference to it"
        )
        return (
            f"to change '{name}', {advice}: '{name}' is part of the member's identity, and an update never changes an "
            "identity"
        )
    declared = f"'{name}' is declared immutable, and an approved scope can never make an immutable field writable"
    if len(address.path) == 1 and name == run.registry.layer(address.layer).identity_field:
        advice = (
            _in_its_create_text(name, "this element")
            if run.history.has_created(element_address(address))
            else f"create a copy of this element with the new '{name}', {EARLIER_CHANGES}, and remove this one, in one "
            "change set that also repoints every reference to it"
        )
        return f"to change '{name}', {advice}: {declared}"
    return declared


def whole_value_text(goal: str, address: Address, outermost: int) -> str:
    """The refusal of an operation at or inside the ``whole_value`` member at step *outermost* of *address*.

    The member to replace is always that outermost one: a change of anything inside it is a change of its identity.
    """
    if outermost == len(address.path) - 1:
        advice = "create a changed copy of it and remove this one"
    else:
        path = _path_text(address.path[: outermost + 1])
        advice = f"create a changed copy of the member around it and remove that member, {path}"
    return (
        f"to {goal}, {advice}, each at its own address, in one change set: a member of a `whole_value` "
        "collection is its own identity, so it is never changed in place"
    )


def replacement_text(
    collection: reg.CollectionDescriptor,
    kind: reg.ElementKindDescriptor | None,
    held: Mapping[str, Any],
    value: Any,
    run: ApplyRun,
) -> str:
    """The refusal of an ``update`` whose *value* does not state the identity of *held*, the member it would replace.

    *kind* is the element kind of *held*, ``None`` where the *collection*'s members have none. Where this change set
    created the member, no exchange is named: its remove is refused, and its ``create`` stands before later updates.
    """
    address = run.address
    carried = value if isinstance(value, Mapping) else {}
    created = run.history.has_created(address)
    if _states_another_identity(carried, held, collection):
        advice = (
            ""
            if created
            else f"to change this member's identity, create a copy of it at the new identity, what changes and "
            f"{EARLIER_CHANGES}, and remove this one, in one change set that also repoints any reference to it; "
        )
        return (
            f"{advice}the replacement carries a different identity, and an update never changes one (a remove and a "
            "create at the same identity is identity-conflict)"
        )
    identity = identity_fields(collection)
    left_out = ", ".join(_left_out(carried, held, collection))
    if not has_an_updatable_field(kind, identity):
        exchange = (
            ""
            if created
            else "; to exchange it, create the new one and remove this one, each at its own address, in one change set "
            "that also repoints any reference to it"
        )
        return (
            f"to keep this member, send it whole, its identity included ({left_out}){exchange}; this update replaces "
            "the whole member, and the replacement does not carry the member's identity"
        )
    only = _one_changeable_field(carried, identity, kind)
    what, field_step = ("one field", _FIELD_STEP) if only is None else (f"'{only}'", _step_text(FieldStep(only)))
    return (
        f"{_field_by_field_text(what, _path_text(address.path, field_step))}; the replacement does not carry the "
        f"member's identity ({left_out})"
    )


def _field_by_field_text(what: str, path: str) -> str:
    """How to change *what* and lose nothing beside it: at its own address *path*, or with all the value holds."""
    return (
        f"to change {what}, update it at its own address, {path}; to change several together, update the whole value, "
        f"and {REST_AS_HELD}"
    )


def _states_another_identity(
    carried: Mapping[str, Any], held: Mapping[str, Any], collection: reg.CollectionDescriptor
) -> bool:
    """Whether *carried* gives an identity field a value *held* does not have; ``null`` is no value."""
    return any(
        carried.get(name) is not None and not values_equal(carried[name], held.get(name))
        for name in identity_fields(collection)
    )


def _left_out(carried: Mapping[str, Any], held: Mapping[str, Any], collection: reg.CollectionDescriptor) -> list[str]:
    """The identity fields *carried* gives no value, less an optional one *held* has no value for either."""
    return [
        name
        for name in identity_fields(collection)
        if carried.get(name) is None and (name not in collection.optional_identity_fields or held.get(name) is not None)
    ]


def _one_changeable_field(
    carried: Mapping[str, Any], identity: tuple[str, ...], kind: reg.ElementKindDescriptor | None
) -> str | None:
    """The one field outside its *identity* a member replacement states, if an ``update`` can give it a value.

    ``None`` for several or none, and for an undeclared one.
    """
    others = [name for name in carried if name not in identity]
    descriptor = kind.get_field(others[0]) if kind is not None and len(others) == 1 else None
    return descriptor.name if descriptor is not None and _is_updatable(descriptor, identity) else None


def _is_updatable(descriptor: reg.FieldDescriptor, identity: tuple[str, ...]) -> bool:
    """Whether an ``update`` can give the field a value; not a collection, whose ``update`` adds and drops nothing."""
    return not descriptor.immutable and descriptor.collection is None and descriptor.name not in identity


def has_an_updatable_field(kind: reg.ElementKindDescriptor | None, identity: tuple[str, ...]) -> bool:
    """Whether *kind* declares a field an ``update`` can change; a task's entry, say, is nothing but its identity."""
    return kind is not None and any(_is_updatable(descriptor, identity) for descriptor in kind.fields)


def _step_text(step: PathStep) -> str:
    return json.dumps(step.to_json(), ensure_ascii=False)


#: The last step of the address of a field still to be named.
_FIELD_STEP = '{"field": <name>}'


def _path_text(path: Sequence[PathStep], *last: str) -> str:
    """*path* in the protocol's own JSON step syntax, with each step of *last* appended as written."""
    return "[" + ", ".join([*(_step_text(step) for step in path), *last]) + "]"


def create_field_advice(cursor: Cursor, descriptor: reg.FieldDescriptor, run: ApplyRun) -> str:
    """What gives the declared field a value, or why nothing does."""
    name, path = descriptor.name, run.address.path
    if cursor.absent_at is not None:
        return absent_object_text(name, path, cursor.absent_at)
    held = cursor.value.get(name)
    if name == UUID_FIELD and held is None:
        return f"to give this one a '{name}', update it at this address to a value no other element or member holds"
    if descriptor.immutable:
        return _held_immutable_advice(cursor, name, held, run)
    if descriptor.collection is None:
        exchange = other_form_text(cursor, name, run) if held is None else ""
        tied = tied_field_text(path)
        rest = f"; {REST_AS_HELD}" if isinstance(held, Mapping) and not tied else ""
        return exchange or f"to give '{name}' a value, update it at this address{tied and f', or, {tied}'}{rest}"
    if held is None:
        return f"'{name}' holds no list here, so no entry can be created in it"
    return f"to add an entry to '{name}', create it at its own address, {_entry_path_text(descriptor.collection, path)}"


def absent_object_text(name: str, path: Sequence[PathStep], absent_at: int) -> str:
    """What gives a value to the field *name* inside an optional object the element does not hold.

    The object named is the outermost absent one, at step *absent_at* of *path*: nothing below it can be updated.
    """
    holder = _path_text(path[: absent_at + 1])
    return f"to give '{name}' a value, update the field that holds it, {holder}, to a whole value: it holds none"


def remove_field_advice(cursor: Cursor, descriptor: reg.FieldDescriptor, run: ApplyRun) -> str:
    """What clears the declared field, or why nothing does."""
    name, path = descriptor.name, run.address.path
    nothing_held = f"leave this remove out: '{name}' holds nothing here"
    if cursor.absent_at is not None:
        return nothing_held
    held = cursor.value.get(name)
    if held is None and name == UUID_FIELD:
        return nothing_held
    if descriptor.immutable:
        return _held_immutable_advice(cursor, name, held, run)
    if descriptor.collection is None:
        if descriptor.required:
            rest = f"; {REST_AS_HELD}" if isinstance(held, Mapping) else ""
            return f"to change '{name}', update it at this address: it is required, so nothing clears it{rest}"
        default = json.dumps(descriptor.default, ensure_ascii=False)
        if values_equal(held, descriptor.default):
            return f"leave this remove out: '{name}' is {default} here already, its value when nothing is stated"
        exchange = other_form_text(cursor, name, run)
        if exchange:
            return exchange
        tied = tied_field_text(path)
        return f"to clear '{name}', update it at this address to {default}{tied and f', or, {tied}'}"
    if not held:
        return nothing_held
    entry = _entry_path_text(descriptor.collection, path)
    order = (
        ", after the create of the one that replaces it where the list must not be empty"
        if descriptor.collection.kind == "list"
        else ""
    )
    return f"to drop an entry of '{name}', remove it at its own address, {entry}{order}"


def tied_field_text(path: Sequence[PathStep]) -> str:
    """The way out where one field's update is refused without another's (a ``wcet`` and its ``wcet_type``).

    Empty for a field of the element itself, which no ``update`` replaces whole.
    """
    if len(path) == 1:
        return ""
    return (
        f"where another field has to change with it, update {_path_text(path[:-1])}, which holds both, and "
        f"{REST_AS_HELD}"
    )


def other_form_text(cursor: Cursor, name: str, run: ApplyRun) -> str:
    """What exchanges the two forms of which an element states exactly one, where *name* is one of them; else ``""``.

    Such forms are a plain field and a list the element may lack altogether. No ``update`` fills or clears that list, so
    no order of updates exchanges them. Whether the element can state both or neither is asked of its own class, with
    the change the operation would make. An element this change set created takes the other form in its create, since a
    remove of it would be refused. Not seen: two forms that are both plain fields, or a pair inside a member.
    """
    address = run.address
    if cursor.kind is None or len(address.path) != 1:
        return ""
    fields = [descriptor for descriptor in cursor.kind.fields if not descriptor.required]
    lists = [descriptor for descriptor in fields if descriptor.collection is not None and descriptor.default is None]
    for listed in lists:
        for plain in (descriptor for descriptor in fields if descriptor.collection is None):
            has_list, has_plain = (cursor.value.get(form.name) is not None for form in (listed, plain))
            if name not in (listed.name, plain.name) or has_list == has_plain:
                continue
            # The element's own name stands for a value of the plain field: any name does, as none is resolved here.
            changed = address.element if has_list else plain.default
            reason = _whole_element_refusal(cursor.kind, {**cursor.value, plain.name: changed})
            if reason:
                new, old = (plain.name, listed.name) if has_list else (listed.name, plain.name)
                advice = (
                    "do so in the create of this element, which is in this change set, with "
                    f"{REST_OF_THE_CREATE}, and leave this operation out"
                    if run.history.has_created(element_address(address))
                    else f"create a copy of this element that does so under another name, {EARLIER_CHANGES}, and "
                    "remove this one, in one change set that also repoints every reference to it"
                )
                return f"to state '{new}' instead of '{old}', {advice}: {reason}, and no update exchanges the two"
    return ""


def _whole_element_refusal(kind: reg.ElementKindDescriptor, element: Mapping[str, Any]) -> str:
    """The rule between its fields that *element* breaks, in its class's own words; ``""`` where it breaks none."""
    try:
        kind.model.model_validate(element)
    except ValidationError as error:
        first = error.errors()[0]
        return "" if first["loc"] else first["msg"].removeprefix("Value error, ")
    return ""


def _held_immutable_advice(cursor: Cursor, name: str, held: Any, run: ApplyRun) -> str:
    if name == UUID_FIELD:
        return (
            f"leave this operation out to keep '{held}', or, where another element or member holds it too, update it "
            "at this address to null, which clears it: it is immutable otherwise"
        )
    return immutable_field_text(cursor, name, run)


def _entry_path_text(collection: reg.CollectionDescriptor, path: Sequence[PathStep]) -> str:
    """The address of one entry of the *collection* at *path*, its identity or key left to fill in."""
    return _path_text(path, '{"key": <key>}' if collection.kind == "map" else '{"member": <identity>}')


def taken_text(what: str, another: str, run: ApplyRun, *, updatable: bool = True) -> str:
    """The refusal of a ``create`` at an identity already held, by *what*, as the text calls it.

    *another* is the ``create`` that takes no held identity. *updatable* says whether an ``update`` changes what is
    held: a map's value at its key, an element or a member at one of its fields.
    """
    path = run.address.path
    if not updatable:
        way_on = "leave this create out"
    elif path and isinstance(path[-1], KeyStep):
        way_on = f"to change {what}, update it at this address"
    else:
        way_on = f"to change {what}, update the field at its own address, {_path_text(path, _FIELD_STEP)}"
        way_on += "" if path else f" ({_NEVER_CHANGED})"
        way_on += f", and {REST_AS_HELD}"
    return f"{way_on}, or {another}: {what} is there already, and a create never overwrites"


def _first_of_each(
    steps: Sequence[PathStep], times: Callable[[PathStep], int]
) -> tuple[list[PathStep], list[PathStep]]:
    """*steps* in two: of equal ones the first *times* says, and the rest."""
    seen: Counter[PathStep] = Counter()
    first: list[PathStep] = []
    rest: list[PathStep] = []
    for step in steps:
        seen[step] += 1
        (first if seen[step] <= times(step) else rest).append(step)
    return first, rest


def omitted_collection_text(field_at: Address, name: str) -> str:
    """The refusal of an ``update`` whose value leaves out the collection *name*, the field at *field_at*."""
    own_field = _path_text(field_at.path[:-1], _FIELD_STEP)
    return f"{_field_by_field_text('one field', own_field)}; this update leaves out '{name}'"


def membership_text(
    collection: reg.CollectionDescriptor, change: MembershipChange, left_out: Sequence[str], at: Address, run: ApplyRun
) -> str:
    """The refusal of a whole-collection ``update`` that makes *change* at *at*.

    *left_out* holds the identity fields a member of the replacement is stated without (:func:`left_out_of_a_member`).
    """
    openings = ["state each member once: this list holds a member once"] if change.repeated else []
    if left_out:
        identity = identity_fields(collection)
        kinds = [run.registry.element_kind(name) for name in collection.member_kinds]
        if any(has_an_updatable_field(kind, identity) for kind in kinds):
            path = _path_text(at.path, '{"member": <identity>}', _FIELD_STEP)
            text = f"{_field_by_field_text('one field of a member', path)}; a member of this list"
            return f"{text} does not carry its identity ({', '.join(left_out)})"
        openings = [f"state each member with its identity ({', '.join(left_out)})"]
        # A member cut short is none to create.
        change = change._replace(added=[])
    return "; ".join([*openings, *_membership_advice(collection, change, at, run)])


def _membership_advice(
    collection: reg.CollectionDescriptor, change: MembershipChange, at: Address, run: ApplyRun
) -> list[str]:
    """The way on for each entry the replacement adds or leaves out, then the rule.

    An entry left out may be forgotten or meant to go, and one stated again after its remove may come from a list
    read before it, so the text names both ways and the client takes the one it means. A create of what this change
    set removed, and a remove of what it created, are refused, so neither is advised.
    """
    history = run.history
    entry = _entry_path_text(collection, at.path)
    again, new = _first_of_each(change.added, lambda step: history.times_removed(step_below(at, step)))
    created, held = _first_of_each(change.removed, lambda step: history.times_created(step_below(at, step)))
    advice: list[str] = []
    if again:
        it, its = _pronouns(again)
        advice.append(
            f"to remove {_steps_text(again)}, leave {it} out of this update; to keep {it}, leave out {its} remove, "
            f"which is in this change set{f'; {REST_AS_HELD}' if collection.member_kinds else ''}"
        )
    if new:
        advice.append(f"to add {_steps_text(new)}, create {_each(new)} at its own address, {entry}")
    if held:
        where = f", after that create, and repoint any reference to {_pronouns(held)[0]}" if new else f", {entry}"
        advice.append(
            f"{_keep_or_drop_text(held, 'with the rest as held')}, remove {_each(held)} at its own address{where}"
        )
    if created:
        _, its = _pronouns(created)
        # A `whole_value` member has no operations inside it, and one at its address may be of an equal member.
        others = "" if collection.member_identity == "whole_value" else ", and every other operation there"
        advice.append(
            f"{_keep_or_drop_text(created, 'as this change set holds it')}, leave out {its} create, which is in this "
            f"change set{others}"
        )
    entries = "keys" if collection.kind == "map" else "members"
    rule = f"an update of a whole collection never changes which {entries} are there"
    return [*advice, f"{rule}, so it comes after any create or remove" if new or held else rule]


def _keep_or_drop_text(steps: Sequence[PathStep], stated: str) -> str:
    it, _ = _pronouns(steps)
    return f"to keep {_steps_text(steps)}, state {it} in this update too, {stated}; to drop {it}"


def _each(steps: Sequence[PathStep]) -> str:
    return "it" if len(steps) == 1 else "each"


def _pronouns(steps: Sequence[PathStep]) -> tuple[str, str]:
    return ("it", "its") if len(steps) == 1 else ("them", "their")


#: How many entries a text names; a list sent with one of its many members leaves all the others out.
_NAMED_ENTRIES = 3


def _steps_text(steps: Sequence[PathStep]) -> str:
    """*steps* named, one of equal members once with their number."""
    unnamed = MemberStep(None)
    named = list(Counter(steps).items())
    texts = [
        ("a member without its identity" if step == unnamed else _step_text(step))
        + (f" ({times} of them)" if times > 1 else "")
        for step, times in named[:_NAMED_ENTRIES]
    ]
    if len(named) > _NAMED_ENTRIES:
        texts.append(f"{sum(times for _, times in named[_NAMED_ENTRIES:])} more")
    return " and ".join([", ".join(texts[:-1]), texts[-1]] if len(texts) > 1 else texts)


def left_out_of_a_member(collection: reg.CollectionDescriptor, before: Any, after: Any) -> list[str]:
    """The identity fields the first member of *after* stated without its whole identity leaves out, or none.

    An optional field counts when a member of *before* that agrees on all the others holds it: a task entry stated
    without its component is that entry cut short, not another one.
    """
    if collection.kind != "list" or collection.member_identity == "whole_value":
        return []
    held_members = before if isinstance(before, list) else []
    for member in after:
        carried = member if isinstance(member, Mapping) else {}
        meant = [held for held in held_members if not _states_another_identity(carried, held, collection)]
        # Without a held member to compare with, only the fields every member must state are left out.
        for held in (*meant, {}):
            left_out = _left_out(carried, held, collection)
            if left_out:
                return left_out
    return []
