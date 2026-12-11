"""The element identity rules: one UUID, one holder; and every holder holds one.

Checks ``rule:identity.duplicate-uuid`` (:func:`check_duplicate_uuids`), warns under ``rule:identity.missing-uuid``
(:func:`check_missing_uuids`) and walks every ``uuid`` the model holds
(:func:`uuid_holders`), which ``rule:text.xml-unrepresentable-character`` judges too. The kinds that carry the
field are the contract's, never a list of this module's.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from pydantic import BaseModel

from swcraft_tools.diagnostics import Subject, SubjectStep, field_step, key_step, member_step
from swcraft_tools.element_identity import UUID_FIELD, uuid_identity
from swcraft_tools.model_registry import (
    KindFacts,
    ModelRegistry,
    current_registry,
    element_identity_of,
    kind_of_loaded,
    loaded_member_identity,
    published_value,
)
from swcraft_tools.model_view import ModelInput, ModelView, as_view
from swcraft_tools.validator.results import ConsistencyIssue, ConsistencyResult, consistency_result

#: One holder: ``(subject, place, value)``, the subject naming the element or member, the place its words.
UuidHolder = tuple[Subject, str, str]

#: One node of an element whose kind declares ``uuid``: ``(steps, holder words, node)``.
UuidNode = tuple[tuple[SubjectStep, ...], str, BaseModel]


def uuid_holders(view: ModelView, registry: ModelRegistry | None = None) -> list[UuidHolder]:
    """Return every stated ``uuid`` of the model, as ``(subject, place, value)``, in registry and read order.

    Each layer one of whose kinds declares the field is read whole, through :func:`layer_uuids`.
    """
    registry = registry or current_registry()
    holders: list[UuidHolder] = []
    for layer in registry.layers_declaring(UUID_FIELD):
        for identity, steps, place, value in layer_uuids(view, layer, registry):
            holders.append((Subject(layer, identity).at(*steps), place, value))
    return holders


def layer_uuids(
    view: ModelView, layer: str, registry: ModelRegistry
) -> Iterator[tuple[str, tuple[SubjectStep, ...], str, str]]:
    """Yield ``(element identity, steps, place, uuid)`` for every stated ``uuid`` of *layer*'s elements, in read order.

    An element's members are walked depth first through the declared collections and nested elements
    (:func:`element_uuid_nodes`). An element of no declared kind is skipped.
    """
    for element in view.elements(layer):
        walked = element_uuid_nodes(layer, element, registry)
        if walked is None:
            continue
        identity, nodes = walked
        for steps, place, node in nodes:
            stated = _uuid_of(node)
            if stated is not None:
                yield identity, steps, place, stated


def element_uuid_nodes(layer: str, element: BaseModel, registry: ModelRegistry) -> tuple[str, list[UuidNode]] | None:
    """Return *element*'s identity and every node of it whose kind declares ``uuid``, stated or not, in walk order.

    Each node is ``(steps, holder words, node)`` (:func:`uuid_nodes`); ``None`` for an element of no declared kind
    of *layer*.
    """
    kind = kind_of_loaded(element, registry.layer(layer).top_level_kinds)
    if kind is None:
        return None
    identity = element_identity_of(layer, element, registry)
    head = element_words(layer, identity)
    return identity, [
        (steps, " ".join((head, *places)), node) for steps, places, node in uuid_nodes(element, kind, registry)
    ]


def element_words(layer: str, identity: str) -> str:
    """Return the words naming the element *identity* of *layer*, as every UUID message names a holder."""
    return f"Element '{identity}' of layer `{layer}`"


def uuid_nodes(
    value: BaseModel, kind: KindFacts, registry: ModelRegistry
) -> Iterator[tuple[tuple[SubjectStep, ...], tuple[str, ...], BaseModel]]:
    """Yield ``(steps, place words, node)`` for *value* and every member nested in it whose kind declares ``uuid``.

    Stated or not, depth first through the declared collections and nested elements, *value* first; a whole-value
    member is named by its value without its ``uuid``. *kind* is *value*'s own.
    """
    if kind.get_field(UUID_FIELD) is not None:
        yield (), (), value
    for field in kind.file_fields:
        name = field.name
        held = published_value(value, name)
        if field.element_kind is not None and isinstance(held, BaseModel):
            for steps, places, node in uuid_nodes(held, registry.kind(field.element_kind), registry):
                yield (field_step(name), *steps), (f"field `{name}`", *places), node
            continue
        collection = field.collection
        if collection is None or not collection.member_kinds:
            continue
        candidates = [registry.kind(name) for name in collection.member_kinds]
        entries: list[tuple[SubjectStep, Any]]
        if isinstance(held, dict):
            entries = [(key_step(key), member) for key, member in held.items()]
        elif isinstance(held, list):
            entries = [(member_step(loaded_member_identity(member, collection, registry)), member) for member in held]
        else:
            continue
        for step, member in entries:
            member_kind = kind_of_loaded(member, candidates)
            if member_kind is None:
                continue
            word = f"{member_kind.kind.replace('_', ' ')} {_spelled(step.value)}"
            for steps, places, node in uuid_nodes(member, member_kind, registry):
                yield (field_step(name), step, *steps), (word, *places), node


def _uuid_of(element: Any) -> str | None:
    """Return the ``uuid`` *element* states; every kind declaring the field holds it under that attribute."""
    return element.uuid


def _spelled(identity: Any) -> str:
    """Return a member identity as a message shows it: ``'p'``, or ``{type: timing, period: 0.01}``."""
    if isinstance(identity, str):
        return f"'{identity}'"
    if isinstance(identity, dict):
        return "{" + ", ".join(f"{key}: {_plain(value)}" for key, value in identity.items()) + "}"
    return _plain(identity)


def _plain(value: Any) -> str:
    if isinstance(value, dict):
        return _spelled(value)
    if isinstance(value, list):
        return "[" + ", ".join(_plain(item) for item in value) + "]"
    return "null" if value is None else str(value)


def check_duplicate_uuids(model_root: ModelInput) -> ConsistencyResult:
    """Report every ``uuid`` two or more elements or members of the model hold."""
    return consistency_result(duplicate_uuid_records(as_view(model_root)))


def duplicate_uuid_records(view: ModelView, registry: ModelRegistry | None = None) -> list[ConsistencyIssue]:
    """Return ``rule:identity.duplicate-uuid``'s findings: one per holder of a UUID another holder holds too.

    Values are compared by ``element_identity.uuid_identity``: two spellings of one UUID, its case or a ``DCE:``
    prefix, are one value; any other value is compared exactly. Each finding's subject is its holder and its message
    names every other holder by layer and name, in the order :func:`uuid_holders` gives, so the editor marks each
    holder's file.
    """
    holders = uuid_holders(view, registry)
    by_value: dict[str, list[UuidHolder]] = {}
    for holder in holders:
        by_value.setdefault(uuid_identity(holder[2]), []).append(holder)
    records: list[ConsistencyIssue] = []
    for subject, place, value in holders:
        group = by_value[uuid_identity(value)]
        if len(group) < 2:
            continue
        # By identity: two holders may share a place's words (one name declared twice).
        others = [other for each, other, _held in group if each is not subject]
        records.append(
            ConsistencyIssue(
                rule="identity.duplicate-uuid",
                message=(
                    f"{place} holds the UUID {value!r}, which {' and '.join(others)} also "
                    f"{'holds' if len(others) == 1 else 'hold'}: a UUID identifies one element, so two holders "
                    "identify neither, and no ARXML is written. Keep it on one holder: `swcraft uuid renew` gives "
                    "every other holder a fresh one; or, on each other one, delete the `uuid` line, or clear it "
                    "with a change set (an `update` of `uuid` to null), which gives that holder a fresh one."
                ),
                subjects=(subject,),
            )
        )
    return records


def check_missing_uuids(model_root: ModelInput) -> ConsistencyResult:
    """Warn about every element that, itself or a member, lacks the ``uuid`` its kind declares."""
    return consistency_result(missing_uuid_records(as_view(model_root)))


def missing_uuid_records(view: ModelView, registry: ModelRegistry | None = None) -> list[ConsistencyIssue]:
    """Return ``rule:identity.missing-uuid``'s findings: one per element with a place of a ``uuid`` kind stating none.

    The subject is the element, so the editor marks its file and a comparison of two revisions
    (``change_report.introduced_findings``) reads a changed count of places as the same finding. An external
    component stub (``external: true``) and its ports are judged like any other element. Not judged: every kind
    that declares no ``uuid`` (the layers never written as ARXML, the interface and type stub kinds, the members that
    are no Identifiable).
    """
    registry = registry or current_registry()
    records: list[ConsistencyIssue] = []
    for layer in registry.layers_declaring(UUID_FIELD):
        for element in view.elements(layer):
            walked = element_uuid_nodes(layer, element, registry)
            if walked is None:
                continue
            identity, nodes = walked
            unheld = [steps for steps, _place, node in nodes if _uuid_of(node) is None]
            if unheld:
                records.append(
                    ConsistencyIssue(
                        rule="identity.missing-uuid",
                        message=_missing_message(layer, identity, unheld),
                        subjects=(Subject(layer, identity),),
                    )
                )
    return records


def _missing_message(layer: str, identity: str, unheld: list[tuple[SubjectStep, ...]]) -> str:
    """Return the sentence counting the places of *identity* that hold no UUID, and the command that gives them."""
    members = sum(1 for steps in unheld if steps)
    parts = ["the element itself"] if len(unheld) > members else []
    if members:
        parts.append(f"{members} of its members")
    count = len(unheld)
    return (
        f"{element_words(layer, identity)} is missing {count} {'UUID' if count == 1 else 'UUIDs'} "
        f"({' and '.join(parts)}): a rename cannot keep its identity, and `swcraft generate test-tables` refuses "
        f"a model whose rows need one. Run `swcraft uuid assign --element {layer}:{identity}` or the editor's Assign "
        "UUIDs; it gives each a fresh UUID and changes nothing else."
    )
