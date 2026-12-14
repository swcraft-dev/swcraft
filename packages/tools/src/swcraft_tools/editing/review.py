"""The two review renderings: what a human is shown before a change set commits.

Each function takes a :class:`~swcraft_tools.editing.engine.ChangeSetProposal` and does
no I/O. :func:`delta_review` asks for ``approved`` (a host calls it through
:func:`~swcraft_tools.editing.plan_review.change_set_review`, which adds a plan's lines);
:func:`render_safety_review` asks for ``safety_approved``, only over a non-empty verdict.

**Client text cannot forge the message**: every non-printable code point of client
text is escaped and every component is bounded. An object or a list is shown as
indented YAML-like lines; a model string stays on its line, and is quoted unless it
is a plain word.

**Every entry is shown**, its values whole where the caller sets no budget. Under a
budget they share that **total** max-min fairly, every ``after`` before any ``before``.
Every bound that bites says what it dropped, with the count, and where it can be read,
or that it cannot be.

**The warning.** A file written whole loses comments, undeclared keys and layout,
so a ``WARNING:`` block stands above the delta; a host highlights it from
:attr:`DeltaReview.warning_lines`, never by matching client text.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeVar

from swcraft_tools.authorization import SafetyChangeKind
from swcraft_tools.editing.address import (
    Address,
    FieldStep,
    KeyStep,
    MemberStep,
    collection_at,
    declared_field_at,
)
from swcraft_tools.editing.delta import elided_fields, mechanical_summary
from swcraft_tools.editing.protocol import ABSENT, DeltaEntry
from swcraft_tools.editing.registry import (
    CollectionDescriptor,
    ElementKindDescriptor,
    FieldDescriptor,
    Registry,
    current,
    kind_among,
    member_kind_of,
)

if TYPE_CHECKING:  # the engine imports the plans, and they import this module
    from swcraft_tools.editing.engine import ChangeSetProposal

__all__ = [
    "DEFAULT_VALUE_BUDGET",
    "DeltaReview",
    "ReviewContext",
    "delta_review",
    "flatten",
    "is_flat",
    "render_address",
    "render_safety_review",
]

#: The key one payload half is allocated under: ``(entry position, half name)``.
K = TypeVar("K")

#: Readable spellings for three non-printable code points (JSON's own short
#: escapes). A convenience only: it never decides **whether** a code point is
#: escaped, so no test may derive an adversary set from it.
_NAMED_ESCAPES: dict[str, str] = {"\t": "\\t", "\n": "\\n", "\r": "\\r"}

#: How long the client's stated intent may be: a sentence fits, a screenful of
#: forged review block does not.
_INTENT_LIMIT = 200

#: How long one element identity may be inside a rendered address. Longer than
#: any identity the storage layer accepts, so a legitimate one is never elided.
_IDENTITY_LIMIT = 200

#: How long one ``summary`` line may be. ``delta.py`` bounds each value, not the
#: number of components it concatenates.
_SUMMARY_LIMIT = 400

#: How much of one collection step is shown inside a rendered address, so that a
#: *path* cannot flood its entry's line. Longer than a member of three references.
_STEP_VALUE_LIMIT = 500

# The number of address steps rendered is a contract fact, resolved per call by
# :func:`_step_limit`, not a constant.

#: How long one rendered entry headline may be, all its components together, so
#: the message is bounded by the entry count times a constant.
_HEADLINE_LIMIT = 1000

#: How many characters of ``before``/``after`` payload one prompt shows in
#: **total** unless its caller says otherwise: a length a chat client's dialog can hold.
DEFAULT_VALUE_BUDGET = 20_000

#: What a whole write loses, one statement of it, below the warning's first line.
#: ``file(s)`` is literal, in the first line and the question too.
_REWRITTEN_SENTENCE = (
    "The file(s) below are rewritten whole, in SWCraft's form, because they cannot be edited line by line.",
    "The model's values change only as the delta says; the layout of the rest of each file moves,",
    "and its comments and any keys SWCraft does not declare are LOST.",
)

#: The lead for removed elements beside a created one: their file is deleted, not
#: rewritten, so the sentence above would say something false of it.
_REMOVED_SENTENCE = (
    "The element(s) below are removed beside a created element and are no rename: the new file is written",
    "whole, and the removed file's comments, layout and any keys SWCraft does not declare are not carried.",
)

#: How many of a rewritten file's undeclared keys its warning line names before
#: ``and N more``: a key is model text, bounded like every other piece of it.
_DROPPED_KEYS_SHOWN = 5

#: What stands before a created or removed value, and before the ``before:`` and
#: ``after:`` of an update: deeper than a heading and than every warning line.
_ENTRY_INDENT = " " * 7

#: What stands before each line of an object or a list under ``before:`` or ``after:``.
_VALUE_INDENT = " " * 9

#: The one half a value stands in without a label: the heading's word says which it is.
_ONLY_HALF = {"create": "after", "remove": "before"}

#: The map keys that are quoted though they are plain words, in lower case: bare,
#: such a line would read as a label or a warning of the renderer's own.
_LABEL_WORDS = frozenset({"before", "after", "warning"})

#: The strings shown without quotes inside an object or a list: one ASCII word, or a
#: UUID. Everything else is quoted, so a string cannot read as a number, a key, a
#: list item or a line of the renderer's own.
_PLAIN_STRING = re.compile(r"[A-Za-z_/][A-Za-z0-9_./@+-]*|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")

#: An element or a field shown without quotes in an address: nothing in it can pass
#: for a step, a mark of the renderer's or the end of the name.
_PLAIN_NAME = re.compile(r"[A-Za-z0-9_./@+~#-]+")

#: The words YAML or a reader takes for a value that is no string, in lower case.
_VALUE_WORDS = frozenset({"null", "true", "false", "yes", "no", "on", "off", "y", "n", "nan", "inf", "infinity"})

#: There is deliberately **no per-half ceiling** and **no minimum share**: see
#: :func:`_shares`. "Never elide a ``create``" is not the rule either: an
#: unconditional exemption would let a megabyte ``create`` push a ``remove`` out
#: of view.


def _escape_char(char: str) -> str:
    """One code point, or its escaped spelling when it is not printable.

    The spelling is JSON's (``\\uXXXX``, a surrogate pair above the BMP).
    """
    if char.isprintable():
        return char
    named = _NAMED_ESCAPES.get(char)
    if named is not None:
        return named
    code = ord(char)
    if code <= 0xFFFF:
        return f"\\u{code:04x}"
    code -= 0x10000
    return f"\\u{0xD800 + (code >> 10):04x}\\u{0xDC00 + (code & 0x3FF):04x}"


def _escape(text: str) -> str:
    """*text* with every non-printable code point replaced by its spelling."""
    if text.isprintable():
        return text
    return "".join(_escape_char(char) for char in text)


def flatten(text: object, limit: int) -> str:
    """*text* as one bounded line carrying no non-printable code point.

    Public so a host composing its own prompt from LLM text (the agent's task
    scope) neutralizes it by the same rule rather than a second spelling of it.

    Escapes before truncating: the bound is over what is *shown*. A bound that
    bites says what it dropped, and the marker counts against *limit* (which must
    hold the marker, about 20 characters), so a caller can lay a prompt out from
    the constant it passed.
    """
    flattened = _escape(str(text))
    if len(flattened) <= limit:
        return flattened
    # The marker's own length changes the count it states. Round 2 re-sizes it for
    # the marker's characters (the one round that can grow the digit count); round
    # 3 is the fixed point.
    dropped = len(flattened) - limit
    for _ in range(3):
        marker = f"… (+{dropped} characters)"
        kept = max(0, limit - len(marker))
        dropped = len(flattened) - kept
    return flattened[:kept] + marker


def is_flat(text: str) -> bool:
    """Whether *text* would survive :func:`flatten`'s escaping unchanged.

    For a caller that would rather **refuse** a value than show it escaped (a
    scope proposal, which is fail-closed) without restating the rule.
    """
    return _escape(text) == text


def _payload(value: object) -> str:
    """One delta value as the JSON a client would send back: escaped, unbounded.

    ``default=str`` degrades an unexpected type instead of raising inside the
    review boundary.
    """
    return _escape(json.dumps(value, ensure_ascii=False, default=str))


def _scalar(value: object) -> str:
    """One scalar, map key or empty container inside a value: a plain word as it is, anything else as JSON."""
    if isinstance(value, str) and _PLAIN_STRING.fullmatch(value) and value.lower() not in _VALUE_WORDS:
        return value
    return _payload(value)


def _key(key: object) -> str:
    """One map key: as :func:`_scalar`, and quoted where it is a word the renderer writes as a label."""
    return _payload(key) if isinstance(key, str) and key.lower() in _LABEL_WORDS else _scalar(key)


def _is_empty(value: object) -> bool:
    """Whether *value* says nothing: null, or an empty string, list or object. ``false`` and ``0`` say something."""
    return value is None or (isinstance(value, str | Mapping | list | tuple) and not value)


def _at_default(value: object, field: FieldDescriptor) -> bool:
    """Whether *value* is the declared default of *field*, compared as JSON text: ``0.0`` is not ``0``."""
    return field.has_default and _payload(value) == _payload(field.default)


def _value_lines(
    value: object, kind: ElementKindDescriptor | None, collection: CollectionDescriptor | None, registry: Registry
) -> list[str]:
    """A non-empty object or list as YAML-like lines, or nothing for a value that fits beside its key.

    *kind* describes an object and *collection* the members of a list; ``None``
    where the registry describes neither, and then every key is listed.
    """
    if isinstance(value, Mapping):
        return _object_lines(value, kind, registry)
    if not isinstance(value, list | tuple):
        return []
    lines: list[str] = []
    for member in value:
        member_kind = None if collection is None else member_kind_of(collection, member, registry)
        nested = _value_lines(member, member_kind, None, registry) or [_scalar(member)]
        lines.append(f"- {nested[0]}")
        lines.extend(f"  {line}" for line in nested[1:])
    return lines


def _object_lines(value: Mapping[Any, Any], kind: ElementKindDescriptor | None, registry: Registry) -> list[str]:
    """One object's lines: the declared fields in contract order, then every other key, then the fields not set.

    A field is named on the last line, and not listed, only where its value is empty
    and is the declared default. A default that says something (``strict``, ``false``)
    is an ordinary line, so no reader needs to know it, and so is an empty value the
    contract does not declare. A key *kind* does not declare is quoted, so it cannot
    pass for a field.
    """
    declared = () if kind is None else kind.fields
    lines: list[str] = []
    not_set: list[str] = []
    for field in declared:
        if field.name not in value:
            continue
        item = value[field.name]
        if _is_empty(item) and _at_default(item, field):
            not_set.append(field.name)
        else:
            lines.extend(_keyed_lines(field.name, item, field, registry))
    names = {field.name for field in declared}
    for key, item in value.items():
        if key not in names:
            lines.extend(_keyed_lines(_key(key) if kind is None else _payload(key), item, None, registry))
    if not_set:
        lines.append(f"(not set: {', '.join(not_set)})")
    return lines


def _keyed_lines(key: str, item: object, field: FieldDescriptor | None, registry: Registry) -> list[str]:
    """``key: item`` on one line, or ``key:`` over the indented lines of an object or a list."""
    nested = _value_lines(item, *_described(field, registry), registry)
    return [f"{key}:", *(f"  {line}" for line in nested)] if nested else [f"{key}: {_scalar(item)}"]


def _described(
    field: FieldDescriptor | None, registry: Registry
) -> tuple[ElementKindDescriptor | None, CollectionDescriptor | None]:
    """The kind and the collection *field* holds, each ``None`` where it holds none."""
    if field is None:
        return None, None
    return (None if field.element_kind is None else registry.element_kind(field.element_kind)), field.collection


def _half(value: object, address: Address, registry: Registry, indent: str) -> str:
    """One ``before`` or ``after`` in full: a scalar as JSON, an object or a list as lines after *indent*.

    The address says what the value is: an element, a declared field's value or a
    member of a collection. A value no descriptor answers for is shown with every key.
    """
    kind: ElementKindDescriptor | None = None
    collection: CollectionDescriptor | None = None
    last = address.path[-1] if address.path else None
    if last is None:
        layer = next((each for each in registry.layers if each.name == address.layer), None)
        kind = None if layer is None else kind_among(layer.top_level_kinds, layer.discriminator, value)
    elif isinstance(last, FieldStep):
        kind, collection = _described(declared_field_at(address.layer, address.path, registry=registry), registry)
    elif isinstance(last, MemberStep):
        owner = collection_at(address.layer, address.path[:-1], registry=registry)
        kind = None if owner is None else member_kind_of(owner, value, registry)
    lines = _value_lines(value, kind, collection, registry)
    return "\n".join(f"{indent}{line}" for line in lines) if lines else _payload(value)


#: Where one elided half can be recovered from. Only a ``before``: ``read``
#: answers the real model and nothing is applied while the prompt is shown, so
#: an ``after`` is not there, and a step is part of the address itself. Where
#: there is no recovery path, the prompt names the only move that works.
_RECOVERY: dict[str, str] = {
    "before": "read the full value with 'read'",
    "after": (
        "not retrievable — nothing has been applied, so 'read' answers the model as it is now. "
        "Answer no and have the client re-submit a smaller change set to see it"
    ),
    "step": (
        "not retrievable — it is part of the address itself. Answer no and have the client "
        "re-submit a smaller change set to see it"
    ),
}


def _elide(rendered: str, budget: int, *, half: str) -> str:
    """*rendered*, or its first *budget* characters with the elision stated.

    *half* (a key of :data:`_RECOVERY`) decides where the sentence says the text can
    be read. An object or a list is cut after a whole line.
    """
    if len(rendered) <= budget:
        return rendered
    if rendered.startswith(" "):
        return _elide_lines(rendered, budget, half=half)
    elided = len(rendered) - budget
    return f"{rendered[:budget]}… ({elided} characters elided; {_RECOVERY[half]})"


def _elide_lines(rendered: str, budget: int, *, half: str) -> str:
    """The whole lines of *rendered* that fit in *budget*, then a line stating what was cut."""
    lines = rendered.split("\n")
    indent = lines[0][: len(lines[0]) - len(lines[0].lstrip(" "))]
    kept = used = 0
    while used + len(lines[kept]) + 1 <= budget:
        used += len(lines[kept]) + 1
        kept += 1
    elided = f"{len(lines) - kept} line(s), {len(rendered) - used} characters elided; {_RECOVERY[half]}"
    return "\n".join([*lines[:kept], f"{indent}… ({elided})"])


def _shares(lengths: dict[K, int], budget: int) -> dict[K, int]:
    """*budget* shared out over *lengths*, max-min fairly.

    Every half is offered an equal share of what is left; the ones that need less
    take it and return the rest to the pool. A delta whose payloads fit the budget
    is rendered whole, and one that does not elides only the halves bigger than an
    equal share, never the small ones next to a flood.

    There is no floor: the equal share already is one (a constant floor could
    never exceed it, since ``remaining >= floor * len(pending)`` is invariant).
    There is **no per-half ceiling**: every half reaching the terminal branch is
    oversized by construction, so a ceiling could only elide content with budget
    left unspent.
    """
    remaining = budget
    pending = dict(lengths)
    shares: dict[K, int] = {}
    while pending:
        offer = remaining // len(pending)
        fits = {key: length for key, length in pending.items() if length <= offer}
        if not fits:
            # `len(pending) * offer <= remaining` by the definition of the offer.
            shares.update(dict.fromkeys(pending, offer))
            break
        for key, length in fits.items():
            shares[key] = length
            remaining -= length
            del pending[key]
    return shares


def _budgets(lengths: dict[tuple[int, str], int], budget: int) -> dict[tuple[int, str], int]:
    """*budget* for every half of a delta: the ``after`` ones first, then the ``before`` ones share what is left."""
    # `read` still shows a cut `before`, and nothing shows a cut `after`.
    afters = _shares({key: length for key, length in lengths.items() if key[1] == "after"}, budget)
    befores = {key: length for key, length in lengths.items() if key[1] == "before"}
    return afters | _shares(befores, budget - sum(afters.values()))


def _step_limit() -> int:
    """The registry's own deepest addressable path, asked per render.

    Never bites a legal address; it is the renderer's half of the depth refusal
    ``scope_proposal.parse_proposal`` makes, bounding a headline whatever a caller
    hands over. Asked per render, not bound at import, so a contract that
    addresses deeper does not have its legal addresses elided.
    """
    return current().max_address_depth


def _name(text: str, limit: int) -> str:
    """An element or a field by name: as it is where it is plain, else quoted as JSON, and bounded."""
    return flatten(text if _PLAIN_NAME.fullmatch(text) else _payload(text), limit)


def _element_name(layer: str, name: str) -> str:
    """The element *name* of *layer*, quoted too where what follows its last dot is a field *layer* declares.

    Bare, ``REQ_1.title`` reads as the field ``title`` of ``REQ_1``, and ``SYS-1.2`` as nothing but a name.
    """
    _, dot, ending = name.rpartition(".")
    if dot and declared_field_at(layer, (FieldStep(ending),), registry=current()) is not None:
        return flatten(_payload(name), _IDENTITY_LIMIT)
    return _name(name, _IDENTITY_LIMIT)


def _flow(value: object) -> str:
    """One value on one line: a scalar as inside a value, a list in brackets, an object in braces with its keys."""
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{_scalar(key)}: {_flow(item)}" for key, item in value.items()) + "}"
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_flow(item) for item in value) + "]"
    return _scalar(value)


def _identity_fields(address: Address, index: int, registry: Registry) -> tuple[FieldDescriptor, ...]:
    """The fields that identify the object member step *index* names, in contract order.

    Empty where they cannot be told, or where the identity lacks a required one or
    holds another key: it is then shown with every key named.
    """
    step = address.path[index]
    if not isinstance(step, MemberStep) or not isinstance(step.member, Mapping):
        return ()
    collection = collection_at(address.layer, address.path[:index], registry=registry)
    kind = None if collection is None else member_kind_of(collection, step.member, registry)
    if collection is None or kind is None:
        return ()
    fields = tuple(f for f in kind.fields if not collection.identity_fields or f.name in collection.identity_fields)
    whole = all(f.name in step.member for f in fields if f.required)
    return fields if whole and set(step.member) <= {f.name for f in fields} else ()


def _stated(member: Mapping[str, Any], fields: tuple[FieldDescriptor, ...]) -> dict[str, Any]:
    """*member* without the fields at their default: leaving one out names the same member."""
    return {f.name: member[f.name] for f in fields if f.name in member and not _at_default(member[f.name], f)}


#: The parts some member of a message leaves out where another one, equal to it in
#: every other part, states them: by the place and the stated parts of the first.
_Contrasts = Mapping[str, frozenset[str]]


def _member_key(address: Address, index: int, stated: Mapping[str, Any]) -> str:
    path = [step.to_json() for step in address.path[:index]]
    return _payload([address.layer, address.element, path, stated])


def _contrasts(addresses: list[Address], registry: Registry) -> _Contrasts:
    """The unset parts that alone tell two members of *addresses* apart, which are then said in words."""
    found: dict[str, frozenset[str]] = {}
    for address in addresses:
        for index, step in enumerate(address.path[: registry.max_address_depth]):
            fields = _identity_fields(address, index, registry)
            if not fields or not isinstance(step, MemberStep):
                continue
            stated = _stated(step.member, fields)
            for field in fields:
                if not field.required and field.name in stated:
                    others = {name: value for name, value in stated.items() if name != field.name}
                    key = _member_key(address, index, others)
                    found[key] = found.get(key, frozenset()) | {field.name}
    return found


def _object_member(address: Address, index: int, registry: Registry, contrasts: _Contrasts) -> str:
    """The identity of an object member, its parts in contract order: ``WheelSWC, WheelRun``.

    A part stands without its name where it is a string and either required or the
    kind's first field; any other is ``name: value``. So an optional part left out
    never makes the rest read as another member, and where it is all that differs
    from a member of the same message it is said: ``no instance``.
    """
    step = address.path[index]
    assert isinstance(step, MemberStep)
    fields = _identity_fields(address, index, registry)
    if not fields:
        return ", ".join(f"{_scalar(key)}: {_flow(value)}" for key, value in step.member.items())
    stated = _stated(step.member, fields)
    said = contrasts.get(_member_key(address, index, stated), frozenset())
    parts: list[str] = []
    for field in fields:
        if field.name in stated:
            value = stated[field.name]
            bare = isinstance(value, str) and (field.required or field is fields[0])
            parts.append(_scalar(value) if bare else f"{field.name}: {_flow(value)}")
        elif field.name in said:
            parts.append(f"no {field.name}" if _is_empty(field.default) else f"{field.name}: {_flow(field.default)}")
    return ", ".join(parts)


def render_address(address: Address) -> str:
    """One address in the form a person reads, on one bounded line: ``layer/element`` plus its steps."""
    return _address(address, {})


def _address(address: Address, contrasts: _Contrasts) -> str:
    """:func:`render_address`, with the unset parts *contrasts* holds said in words.

    A field step is ``.name``; a map entry is ``[key "RAM0"]`` and a member named by
    a scalar ``[member "pSpeed"]``, so neither passes for the other; a member named by
    an object is `` [WheelSWC, WheelRun]`` (:func:`_object_member`). The element and
    every step are client text, escaped, quoted where ambiguous and bounded, and at
    most :func:`_step_limit` steps are shown, with the rest counted.
    """
    step_limit = _step_limit()
    registry = current()
    rendered = (
        address.layer if address.element is None else f"{address.layer}/{_element_name(address.layer, address.element)}"
    )
    for index, step in enumerate(address.path[:step_limit]):
        if isinstance(step, FieldStep):
            rendered += f".{_name(step.field, _STEP_VALUE_LIMIT)}"
        elif isinstance(step, KeyStep):
            rendered += f"[key {_elide(_payload(step.key), _STEP_VALUE_LIMIT, half='step')}]"
        elif isinstance(step, MemberStep) and isinstance(step.member, Mapping):
            member = _object_member(address, index, registry, contrasts)
            rendered += f" [{_elide(member, _STEP_VALUE_LIMIT, half='step')}]"
        elif isinstance(step, MemberStep):
            rendered += f"[member {_elide(_payload(step.member), _STEP_VALUE_LIMIT, half='step')}]"
        else:  # pragma: no cover - `PathStep` is a closed union of the three
            rendered += f"[{step}]"
    if len(address.path) > step_limit:
        rendered += f"… (+{len(address.path) - step_limit} steps not shown)"
    return rendered


def _is_labelled(entry: DeltaEntry, half: str) -> bool:
    """Whether *half* stands under a label: always, but for the one value of a ``create`` or a ``remove``."""
    return _ONLY_HALF.get(entry.operation) != half


def _render_entry(position: int, entry: DeltaEntry, halves: dict[str, str], contrasts: _Contrasts) -> list[str]:
    """One delta entry: its operation, its address, and the halves it carries.

    The delta's own summary repeats those three and is left out; any other is shown.

    *halves* holds the rendered ``before``/``after`` text, and **presence is the
    distinction**: an absent half produces no line, a ``None`` one ``null``. A
    ``create`` has no ``before``, and ``before: null`` would say otherwise. The value
    of a ``create`` or a ``remove`` follows the heading with no label; a summary of
    a removed element says that it is one, above the value.
    """
    headline = f"  {position}. {entry.operation} {_address(entry.address, contrasts)}"
    if entry.origin == "server":
        headline += " [added by the server]"
    elif entry.origin == "client_and_server":
        headline += " [the server added to this]"
    if entry.summary and entry.summary != mechanical_summary(entry.operation, entry.address, entry.before, entry.after):
        headline += f" — {flatten(entry.summary, _SUMMARY_LIMIT)}"
    lines = [flatten(headline, _HEADLINE_LIMIT)]
    for half in ("before", "after"):
        if half not in halves:
            continue
        if half == "before" and entry.before_form is not None:
            lines.append(f"{_ENTRY_INDENT}({_elision_sentence(entry)})")
        value = halves[half]
        is_block = value.startswith(" ")
        if _is_labelled(entry, half):
            lines.append(f"{_ENTRY_INDENT}{half}:" if is_block else f"{_ENTRY_INDENT}{half}: {value}")
        elif not is_block:
            lines.append(f"{_ENTRY_INDENT}{value}")
        if is_block:
            lines.extend(value.split("\n"))
    return lines


def _elision_sentence(entry: DeltaEntry) -> str:
    """What a summarised ``before`` left out, with the counts, and where the whole value is read.

    Each counted collection is named with its count (an empty one dropped nothing
    and is left out), then how many other fields the summary does not show.
    """
    counted, hidden = elided_fields(entry, registry=current())
    parts = [f"{count} {name}" for name, count in counted.items() if count]
    if hidden:
        parts.append(f"{hidden} other field{'' if hidden == 1 else 's'}")
    dropped = ", ".join(parts) if parts else "only empty collections"
    return flatten(
        f"this is a {entry.before_form}, the whole value is elided: {dropped}; {_RECOVERY['before']}", _SUMMARY_LIMIT
    )


def _rewritten_warning(proposal: ChangeSetProposal) -> list[str]:
    """The warning block: what the delta cannot show, with every element it names.

    Every element is listed: the one boolean approves them all. Every component
    is flattened (a layer and a reason too: this is handed a proposal, not a
    promise), so each returned item is one line, which :func:`delta_review`'s span
    counts on. A rename names its old identity, ``(renamed from X)``; a file with
    undeclared keys names the ones dropped, at most :data:`_DROPPED_KEYS_SHOWN`.
    Removed elements follow under :data:`_REMOVED_SENTENCE`.
    """
    lines = [f"WARNING: more than the delta will change in {len(proposal.rewritten)} file(s)."]
    rewritten = [file for file in proposal.rewritten if not file.removed]
    removed = [file for file in proposal.rewritten if file.removed]
    for lead, files in ((_REWRITTEN_SENTENCE, rewritten), (_REMOVED_SENTENCE, removed)):
        if not files:
            continue
        lines.extend(lead)
        for file in files:
            name = f"{flatten(file.layer, _IDENTITY_LIMIT)}/{_element_name(file.layer, file.identity)}"
            if file.renamed_from is not None:
                name += f" (renamed from {_element_name(file.layer, file.renamed_from)})"
            lines.append(f"  - {name}: {flatten(file.reason, _SUMMARY_LIMIT)}{_dropped_keys(file.dropped_keys)}")
    return lines


def _dropped_keys(keys: tuple[str, ...]) -> str:
    """``; drops the undeclared key(s) 'a', 'b'`` for a warning line, or nothing when *keys* is empty."""
    if not keys:
        return ""
    shown = ", ".join(f"'{flatten(key, _IDENTITY_LIMIT)}'" for key in keys[:_DROPPED_KEYS_SHOWN])
    more = len(keys) - _DROPPED_KEYS_SHOWN
    return f"; drops the undeclared key(s) {shown}" + (f" and {more} more" if more > 0 else "")


@dataclass(frozen=True)
class ReviewContext:
    """What a caller knows about a change set that its delta does not show, as lines of the first question.

    Whoever composes a line bounds the client text in it. ``remark`` stands below the warning block.
    """

    heading: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    remark: str = ""


@dataclass(frozen=True)
class DeltaReview:
    """One question's text; the answer is bound to ``text`` and to nothing else."""

    text: str
    #: The warning's ``[start, end)`` in ``text.split("\\n")``, zero-based, for a highlight.
    warning_lines: tuple[int, int] | None
    #: The budget cut an ``after``, readable nowhere before the commit: put such a question to nobody.
    is_after_cut: bool = False


def _opening(proposal: ChangeSetProposal, context: ReviewContext) -> tuple[list[str], tuple[int, int] | None]:
    """The first question's lines above the delta, and the span of the warnings among them.

    All warnings stand next to each other with nothing else between them, because a host highlights one span.
    """
    intent = flatten(proposal.intent, _INTENT_LIMIT) if proposal.intent else "(not stated)"
    lines = ["Review this change set before it is committed.", ""]
    lines.extend(_escape(line) for line in context.heading)
    lines.extend([f"Intent: {intent}", ""])
    warnings = [_escape(line) for line in context.warnings]
    if proposal.rewritten:
        warnings.extend(_rewritten_warning(proposal))
    span = (len(lines), len(lines) + len(warnings)) if warnings else None
    if warnings:
        lines.extend([*warnings, ""])
    if context.remark:
        lines.extend([_escape(context.remark), ""])
    return lines, span


def delta_review(
    proposal: ChangeSetProposal,
    context: ReviewContext | None = None,
    *,
    value_budget: int | None = DEFAULT_VALUE_BUDGET,
) -> DeltaReview:
    """The first question: the intent, the exact delta, and "commit this?".

    The **delta**, never the requested operations: a ``remove`` whose referrers
    are cleared produces cascade entries nobody asked for by name, and the human
    decides over what would land. A file written whole adds a warning above the
    delta, and the question names the rewrite. *context* adds what the caller
    knows, and nothing of it replaces a line of the delta.

    Args:
        value_budget: how many characters all ``before``/``after`` values may take
            together, the ``after`` ones served first; ``None`` shows every value whole.

    Returns:
        The message, ending in the question the boolean answers, the warning's
        lines, taken as they are composed, and whether an ``after`` was cut.
    """
    entries = list(proposal.delta)
    lines, warning_lines = _opening(proposal, context or ReviewContext())
    lines.append(f"The exact delta ({len(entries)} entr{'y' if len(entries) == 1 else 'ies'}):")
    if not entries:
        lines.append("  (none)")
    # Rendered in full first: a share depends on every other half. Every entry,
    # because the boolean commits every entry: there must be no `entries[:limit]`.
    # Nor can a long change set be split: the staged result is validated whole.
    registry = current()
    payloads = {
        (position, half): _half(
            getattr(entry, half),
            entry.address,
            registry,
            _VALUE_INDENT if _is_labelled(entry, half) else _ENTRY_INDENT,
        )
        for position, entry in enumerate(entries)
        for half in ("before", "after")
        if getattr(entry, half) is not ABSENT
    }
    lengths = {key: len(text) for key, text in payloads.items()}
    budgets = lengths if value_budget is None else _budgets(lengths, value_budget)
    is_after_cut = any(half == "after" and lengths[index, half] > budgets[index, half] for index, half in payloads)
    # Grouped once: the entry count is unbounded, and a rescan per entry is quadratic.
    by_position: dict[int, dict[str, str]] = {}
    for (index, half), text in payloads.items():
        by_position.setdefault(index, {})[half] = _elide(text, budgets[(index, half)], half=half)
    contrasts = _contrasts([entry.address for entry in entries], registry)
    for position, entry in enumerate(entries):
        lines.extend(_render_entry(position + 1, entry, by_position.get(position, {}), contrasts))
    question = "Commit exactly this delta?"
    whole = sum(1 for file in proposal.rewritten if not file.removed)
    if whole:
        question = f"Commit exactly this delta and rewrite {whole} file(s) whole?"
    lines.extend(["", f"Nothing has been applied yet and the model is byte-identical. {question}"])
    return DeltaReview("\n".join(lines), warning_lines, is_after_cut)


def render_safety_review(proposal: ChangeSetProposal) -> str:
    """The second question: only the safety changes, and "approve those too?".

    The opening sentence follows the kinds present: a
    :data:`~swcraft_tools.authorization.SafetyChangeKind.GRANT_PARTITION_TRUST`
    widens a permission rather than weakening a check, so grants alone open
    "widens a permission", a grant beside another kind opens both, and every
    other set "weakens a check".

    Returns:
        The elicitation message, ending in the question the boolean answers.

    Raises:
        ValueError: the verdict is empty, so there is no second question. A host
            that asked one anyway would show an empty prompt and read the answer
            as an approval of nothing.
    """
    changes = proposal.safety.changes
    if not changes:
        raise ValueError(
            "render_safety_review was called over a change set with no safety change: "
            "an empty SafetyVerdict means there is no second question to ask"
        )
    if all(change.kind is SafetyChangeKind.GRANT_PARTITION_TRUST for change in changes):
        opening, subject = "This change set widens a permission.", "the widening"
    elif any(change.kind is SafetyChangeKind.GRANT_PARTITION_TRUST for change in changes):
        opening = "This change set weakens a check and widens a permission."
        subject = "the weakening and the widening"
    else:
        opening, subject = "This change set weakens a check.", "the weakening"
    lines = [
        opening,
        "",
        "The safety guard is always on and is orthogonal to the delta you just reviewed:",
        f"approving the delta is not approving {subject} below.",
        "",
    ]
    # Every weakening, flattened (`describe()` interpolates client identities): one
    # boolean approves all of them.
    lines.extend(f"  - {flatten(change.describe(), _SUMMARY_LIMIT)}" for change in changes)
    # The guard's notes (an ambiguous rename pairing; a rated consumer port moved
    # onto a stub, which says the interface became uncheckable and reaches no
    # unconnected port and no connection whose provider end or consumer changed)
    # go BELOW the list, never instead of any of it, flattened and bounded: the
    # weakenings are what the boolean answers for, and a note that displaced one
    # would buy an approval.
    if proposal.safety.notes:
        lines.append("")
        lines.extend(f"  note: {flatten(note, _SUMMARY_LIMIT)}" for note in proposal.safety.notes)
    lines.extend(["", f"Approve {subject} as well?"])
    return "\n".join(lines)
