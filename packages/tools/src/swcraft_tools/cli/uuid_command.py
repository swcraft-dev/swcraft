"""``swcraft uuid assign|renew``: write ``uuid`` values through the editing engine, without a review prompt.

``assign`` gives a UUID to every element, member and event occurrence of a kind declaring ``uuid`` that holds
none, in the element ``--element`` names or in the whole model; it never replaces a value. ``renew`` repairs
every UUID the model holds more than once: of each one's holders, one keeps it (not the named element's
addresses, else the first in model order) and every other gets a fresh value. Each value is minted by
``element_identity.mint_uuid()``, the product's one minting function. A duplicate is the same bytes, as Pass D and
the engine's identity pass judge one: two spellings of one UUID are two values here.

The run: the baseline token is taken, the model read whole and the token taken again (two differing tokens are
a model changed while it was read); the operations go to ``editing.engine.handle_request`` as one change set
stating that baseline, so the engine's ``stale-baseline`` covers the time after. Per element, its own value is one
``update`` and each other field holding one to write is one ``update`` restating it whole (:func:`_plan`).

**The ``cli-uuid`` boundary**: this command commits without a review prompt because it can write nothing but ``uuid``
values, and it is held to that: it approves a proposal only when every delta entry lies inside an element the command
named and ends at the ``uuid`` field a kind declares (a key ``uuid`` inside a value, such as a record ``init``'s, is
data and declined), no entry removes one, for ``assign`` no entry replaces a held one, for ``renew`` no entry adds one
where none was held, nothing is written whole, each written file differs from its baseline text in ``uuid`` values alone
(a held ``uuid`` line keeps its indentation, key and comment, an added one is a bare ``uuid`` line, every other line,
comments and layout included, stays byte for byte) and no safety change is reported; it answers the safety question no
and is recorded as ``channel: "cli-uuid"``. This module is the one module outside ``editing/`` that imports it
(``test_editing_package_boundaries.py``), and it takes the engine's entry, the review types, the address resolution and
the baseline token alone.

What it does not reach: a ``uuid`` nested inside a whole-value member (no such kind is declared; the member's
own is restated); which holder keeps a duplicated UUID beyond that fixed rule; and the person's choice of a
value. Its messages name elements by layer and identity, never a path.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, NoReturn

from pydantic import BaseModel

from swcraft_tools import element_identity
from swcraft_tools.cli.messages import model_read_failure_sentence, read_failure_sentence
from swcraft_tools.cli.project_args import check_toolchain_pin, guard_project_flag
from swcraft_tools.element_identity import UUID_FIELD
from swcraft_tools.model_registry import (
    KindFacts,
    ModelRegistry,
    current_registry,
    element_identity_of,
    kind_of_loaded,
    loaded_member_identity,
    published_value,
)
from swcraft_tools.model_state import ElementParseError
from swcraft_tools.model_view import ModelView
from swcraft_tools.project import SwcraftProject, require_project

if TYPE_CHECKING:
    from swcraft_tools.editing.authorization import ApprovalDecision
    from swcraft_tools.editing.engine import ChangeSetProposal

__all__ = [
    "CHANNEL",
    "Holder",
    "Plan",
    "ReadModel",
    "add_uuid_parser",
    "assign_plan",
    "cmd_uuid",
    "decline_reason",
    "model_holders",
    "renew_plan",
    "uuid_boundary",
]

#: The review channel this command's boundary is recorded under on ``change_set_approved``.
CHANNEL = "cli-uuid"

#: The two forms of the command.
ACTIONS = ("assign", "renew")

#: The whole-value collection strategy: a member is identified by its whole value.
_WHOLE_VALUE = "whole_value"

#: A line the command may add: a ``uuid`` key and its plain value alone, no comment, no other key, no item dash.
_UUID_LINE = re.compile(r" *uuid: [^\s#]\S*\r?\n?")

#: A ``uuid`` key line the command may change: its value, quoted or plain, apart from the indentation, the item
#: dashes of a list item the key leads, the key and an inline comment, each of which must stay byte for byte. A plain
#: value holds no ``#``, no ``: `` and no flow indicator, so a line inside a flow collection, where another key could
#: follow the value, never matches.
_HELD_UUID_LINE = re.compile(
    r"(?P<key> *(?:- +)*uuid: +)"
    r"(?:'(?:[^'\r\n]|'')*'|\"(?:[^\"\\\r\n]|\\.)*\"|[^\s,\[\]{}#'\":](?:[^\r\n,\[\]{}#:]|:(?=\S))*?)"
    r"(?P<rest>(?: +#[^\r\n]*)?\r?\n?)"
)

#: One address path step as the protocol spells it: ``{"field": …}``, ``{"member": …}`` or ``{"key": …}``.
Step = dict[str, Any]

#: The element an address names: ``(layer, identity)``.
ElementKey = tuple[str, str]


@dataclass(frozen=True)
class Holder:
    """One element, member or event occurrence of a kind declaring ``uuid``, and where an update reaches it.

    ``path`` is the node's address path inside its element (``()`` for the element itself). For an occurrence
    of a whole-value list, ``position`` is its index and ``path`` the list's path, since an occurrence has no
    address of its own; ``position`` is ``None`` for every other holder. ``root`` is the element the node lies in.
    """

    layer: str
    element: str
    path: tuple[Step, ...]
    words: str
    held: str | None
    node: BaseModel
    position: int | None = None
    root: BaseModel | None = None

    @property
    def key(self) -> ElementKey:
        return self.layer, self.element


@dataclass
class Plan:
    """What one run would write: the operations, the elements they change and how many values."""

    operations: list[dict[str, Any]] = field(default_factory=list)
    named: set[ElementKey] = field(default_factory=set)
    values: int = 0


def add_uuid_parser(subparsers: argparse._SubParsersAction) -> None:
    """The ``swcraft uuid`` parser: the form, the element, the dry run and the project."""
    uuid_parser = subparsers.add_parser(
        "uuid",
        help="Give elements and members their UUIDs through the editing engine, without a review prompt: "
        "'assign' gives one to each that holds none, 'renew' gives a fresh one to all but one holder of a "
        "UUID held twice; it writes uuid values and nothing else",
    )
    uuid_parser.add_argument(
        "action",
        choices=list(ACTIONS),
        metavar="ACTION",
        help="'assign' (where none is held; never replaces a value) or 'renew' (repairs every duplicated UUID)",
    )
    uuid_parser.add_argument(
        "--element",
        default=None,
        type=_element_argument,
        metavar="LAYER:IDENTITY",
        help="The one element to work on, by its layer and its name (a requirement's id); for 'renew' its "
        "addresses yield, and every other duplicate is repaired too; default: the whole model",
    )
    uuid_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print how many values in how many elements it would write, and write nothing",
    )
    uuid_parser.add_argument("--project", default=None, metavar="PATH", help="Path to swcraft.yaml manifest (required)")


def _element_argument(raw: str) -> ElementKey:
    """argparse's ``type=`` for ``--element``: ``LAYER:IDENTITY``, both halves non-empty (exit 2 otherwise)."""
    layer, colon, identity = raw.partition(":")
    if not colon or not layer or not identity:
        raise argparse.ArgumentTypeError(f"expected LAYER:IDENTITY, such as swc:BrakeCtrl, got {raw!r}")
    return layer, identity


def cmd_uuid(args: argparse.Namespace) -> None:
    """``swcraft uuid assign|renew``: one change set of ``uuid`` values, committed through the engine.

    Exit 0: committed, or nothing to do. Exit 1, ``Error:`` on stderr: an unreadable project or model, a pin
    mismatch, an ``--element`` naming no layer or element, a model changed while it was read, ``assign`` on a
    model holding a duplicated UUID (naming the holders and ``renew``), the engine's refusal (its code and
    sentence) and a proposal the boundary declined (its reason). Not reached: argparse's usage error (exit 2),
    and the engine's raised faults, which propagate as every command's do.
    """
    guard_project_flag(args, "uuid")
    project = _project(args)
    registry = current_registry()
    model_root = project.resolved_model_root
    model = _read_model(model_root, registry, args.element)
    if args.action == "assign":
        _refuse_duplicates(model)
        plan = assign_plan(model, args.element, dry_run=args.dry_run)
    else:
        plan = renew_plan(model, args.element, dry_run=args.dry_run)
    if not plan.values:
        print(_nothing_sentence(args.action, args.element))
        return
    if args.dry_run:
        print(f"Would {args.action} {plan.values} UUID(s) in {len(plan.named)} element(s); nothing was written:")
        _print_elements(plan.named)
        return
    _commit(project, plan, model.baseline, args.action)


def _project(args: argparse.Namespace) -> SwcraftProject:
    """The project ``--project`` names, its pin checked; a refusal names no path (exit 1)."""
    try:
        project = require_project(args.project)
    except Exception as exc:  # noqa: BLE001 -- entry: a project that cannot be read is one path-free Error: line
        print(f"Error: the project could not be read: {read_failure_sentence(exc)}", file=sys.stderr)
        sys.exit(1)
    check_toolchain_pin(project, args.command)
    return project


@dataclass(frozen=True)
class ReadModel:
    """The model as one run read it: every holder in model order, and the baseline both tokens agreed on."""

    holders: tuple[Holder, ...]
    baseline: str


def _read_model(model_root: str, registry: ModelRegistry, element: ElementKey | None) -> ReadModel:
    """Read the model whole between two baseline tokens; exit 1 on a read failure or a model changed meanwhile.

    Every declared layer is read, so a file that cannot be read refuses the run in any layer, as ``list`` does.
    """
    from swcraft_tools.editing.staging import baseline_token  # noqa: PLC0415 -- start-up: the editing engine loads for `swcraft uuid` alone

    try:
        before = baseline_token(model_root)
        view = ModelView(model_root)
        # Every layer, not only those declaring `uuid`: a model any file of which cannot be read is refused whole.
        for facts in registry.layers:
            view.elements(facts.name)
        if element is not None:
            _require_element(view, registry, element)
        holders = tuple(model_holders(view, registry))
        after = baseline_token(model_root)
    except ElementParseError as exc:
        _fail("\nError: ".join(exc.render_lines(full_path=False)))
    except Exception as exc:  # noqa: BLE001 -- entry: a model that cannot be read is one path-free Error: line
        _fail(f"the model could not be read: {model_read_failure_sentence(exc)}")
    if before != after:
        _fail("the model changed while it was read; nothing was written. Run the command again.")
    return ReadModel(holders, before)


def _require_element(view: ModelView, registry: ModelRegistry, element: ElementKey) -> None:
    """Exit 1 unless *element*'s layer is declared and holds an element of that identity."""
    layer, identity = element
    if layer not in {facts.name for facts in registry.layers}:
        _fail(f"--element names the layer {layer!r}, which the model does not declare.")
    if not any(element_identity_of(layer, each, registry) == identity for each in view.elements(layer)):
        _fail(f"--element names {layer}:{identity}, and the layer `{layer}` holds no element {identity!r}.")


def _fail(message: str) -> NoReturn:
    print(f"Error: {message}", file=sys.stderr)
    sys.exit(1)


def model_holders(view: ModelView, registry: ModelRegistry) -> Iterator[Holder]:
    """Yield every holder of the model, stated or not, in model order.

    The contract's layer order, then each layer's read order, then depth first through the element's declared
    collections and nested elements, as ``validator.uuid_holders`` walks.
    """
    for layer in registry.layers_declaring(UUID_FIELD):
        for element in view.elements(layer):
            kind = kind_of_loaded(element, registry.layer(layer).top_level_kinds)
            if kind is None:
                continue
            identity = element_identity_of(layer, element, registry)
            walk = _Walk(layer, identity, f"element {layer}:{identity}", registry, element)
            yield from _nodes(walk, element, kind, (), ())


@dataclass(frozen=True)
class _Walk:
    """The element one walk is inside, and the registry it reads the kinds from."""

    layer: str
    element: str
    words: str
    registry: ModelRegistry
    root: BaseModel

    def holder(self, path: tuple[Step, ...], words: tuple[str, ...], node: BaseModel) -> Holder:
        joined = " ".join((self.words, *words))
        return Holder(self.layer, self.element, path, joined, _uuid_of(node), node, root=self.root)


def _uuid_of(node: BaseModel) -> str | None:
    """Return the ``uuid`` *node* states; every kind declaring the field holds it under that attribute."""
    held: str | None = getattr(node, UUID_FIELD)
    return held


def _nodes(
    walk: _Walk, value: BaseModel, kind: KindFacts, path: tuple[Step, ...], words: tuple[str, ...]
) -> Iterator[Holder]:
    """Yield *value* and every member nested in it whose kind declares ``uuid``, depth first.

    An occurrence of a whole-value list yields its own ``uuid`` alone, reached by restating the list.
    """
    registry = walk.registry
    if kind.get_field(UUID_FIELD) is not None:
        yield walk.holder(path, words, value)
    for declared in kind.file_fields:
        name = declared.name
        held = published_value(value, name)
        here = (*path, {"field": name})
        if declared.element_kind is not None and isinstance(held, BaseModel):
            yield from _nodes(walk, held, registry.kind(declared.element_kind), here, (*words, f"field `{name}`"))
            continue
        collection = declared.collection
        if collection is None or not collection.member_kinds:
            continue
        candidates = [registry.kind(member) for member in collection.member_kinds]
        for position, (step, member) in enumerate(_entries(held, collection, registry)):
            member_kind = kind_of_loaded(member, candidates)
            if member_kind is None:
                continue
            word = (*words, f"{member_kind.kind.replace('_', ' ')} {step.get('member', step.get('key'))!r}")
            if collection.member_identity != _WHOLE_VALUE:
                yield from _nodes(walk, member, member_kind, (*here, step), word)
            elif member_kind.get_field(UUID_FIELD) is not None:
                yield replace(walk.holder(here, word, member), position=position)


def _entries(held: Any, collection: Any, registry: ModelRegistry) -> list[tuple[Step, Any]]:
    if isinstance(held, dict):
        return [({"key": key}, member) for key, member in held.items()]
    if isinstance(held, list):
        return [({"member": loaded_member_identity(member, collection, registry)}, member) for member in held]
    return []


# ---------------------------------------------------------------------------
# The two plans
# ---------------------------------------------------------------------------


def assign_plan(model: ReadModel, element: ElementKey | None, *, dry_run: bool) -> Plan:
    """The ``update`` of every holder of *element* (or of the model) that holds no UUID, each with a fresh value."""
    chosen = {
        id(holder) for holder in model.holders if holder.held is None and (element is None or holder.key == element)
    }
    return _plan(model.holders, chosen, dry_run=dry_run)


def renew_plan(model: ReadModel, element: ElementKey | None, *, dry_run: bool) -> Plan:
    """The ``update`` of every holder of a duplicated UUID but the one that keeps it, each with a fresh value.

    The keeper of each duplicated UUID is the first holder in model order outside *element*; when every holder
    lies inside *element*, the first of them.
    """
    chosen: set[int] = set()
    for group in _duplicated(model.holders).values():
        outside = [holder for holder in group if holder.key != element]
        keeper = (outside or group)[0]
        chosen.update(id(holder) for holder in group if holder is not keeper)
    return _plan(model.holders, chosen, dry_run=dry_run)


def _duplicated(holders: Sequence[Holder]) -> dict[str, list[Holder]]:
    """Every UUID two or more of *holders* hold, in any spelling of it, with its holders in model order.

    The key is ``element_identity.uuid_identity``'s form, the one ``rule:identity.duplicate-uuid`` compares by.
    """
    by_value: dict[str, list[Holder]] = {}
    for holder in holders:
        if holder.held is not None:
            by_value.setdefault(element_identity.uuid_identity(holder.held), []).append(holder)
    return {value: group for value, group in by_value.items() if len(group) > 1}


def _plan(holders: Sequence[Holder], chosen: set[int], *, dry_run: bool) -> Plan:
    """The operations giving each chosen holder a fresh value; nothing is minted on a dry run.

    Each value is minted in model order onto the holder's node, which the command read and alone holds. Then, per
    element in the order met, its own ``uuid`` is one ``update`` at that field, and each other field holding a chosen
    holder is one ``update`` restating the field whole from the element's nodes: the engine validates the whole
    element after each operation, so one per value is quadratic in the element's size.
    """
    plan = Plan()
    fields: dict[ElementKey, list[str]] = {}
    firsts: dict[ElementKey, Holder] = {}
    for holder in holders:
        if id(holder) not in chosen:
            continue
        plan.values += 1
        plan.named.add(holder.key)
        if dry_run:
            continue
        value = element_identity.mint_uuid()
        object.__setattr__(holder.node, UUID_FIELD, value)
        if not holder.path:
            plan.operations.append(_update(holder, ({"field": UUID_FIELD},), value))
            continue
        firsts.setdefault(holder.key, holder)
        named = fields.setdefault(holder.key, [])
        if holder.path[0]["field"] not in named:
            named.append(holder.path[0]["field"])
    for key, names in fields.items():
        first = firsts[key]
        assert first.root is not None  # `model_holders` gives every holder its element
        stated = first.root.model_dump(mode="json", by_alias=True, exclude_defaults=True)
        plan.operations.extend(_update(first, ({"field": name},), stated[name]) for name in names)
    return plan


def _update(holder: Holder, path: tuple[Step, ...], value: Any) -> dict[str, Any]:
    address = {"layer": holder.layer, "element": holder.element, "path": [dict(step) for step in path]}
    return {"operation": "update", "address": address, "value": value}


def _refuse_duplicates(model: ReadModel) -> None:
    """Exit 1 when the model holds a UUID twice, naming every holder and ``swcraft uuid renew``.

    Pass D refuses every change set but a repair while a duplicate stands, so ``assign`` could commit nothing.
    """
    duplicated = _duplicated(model.holders)
    if not duplicated:
        return
    lines = [
        f"  {group[0].held!r} is held by {' and '.join(each.words for each in group)}" for group in duplicated.values()
    ]
    _fail(
        "the model holds a UUID more than once, and no UUID can be assigned until that is repaired:\n"
        + "\n".join(lines)
        + "\nRun `swcraft uuid renew` to give all but one holder of each a fresh UUID, then run this again."
    )


def _nothing_sentence(action: str, element: ElementKey | None) -> str:
    where = "the model" if element is None else f"{element[0]}:{element[1]}"
    if action == "assign":
        return f"Nothing to assign: every element and member of {where} that carries a UUID holds one."
    return "Nothing to renew: the model holds no UUID twice."


def _print_elements(named: set[ElementKey]) -> None:
    for layer, identity in sorted(named):
        print(f"  {layer}:{identity}")


# ---------------------------------------------------------------------------
# The engine round trip and the boundary
# ---------------------------------------------------------------------------


def uuid_boundary(
    named: set[ElementKey], declined: list[str], action: str
) -> Callable[[ChangeSetProposal], ApprovalDecision]:
    """The ``cli-uuid`` review boundary of *action* over the elements *named*; a decline's reason goes to *declined*."""
    from swcraft_tools.editing.authorization import ApprovalDecision  # noqa: PLC0415 -- start-up: the editing engine loads for `swcraft uuid` alone

    def review(proposal: ChangeSetProposal) -> ApprovalDecision:
        reason = decline_reason(proposal, named, action)
        if reason is not None:
            declined.append(reason)
        return ApprovalDecision(
            change_set_id=proposal.change_set_id,
            baseline=proposal.baseline,
            approved=reason is None,
            safety_approved=False,
            channel=CHANNEL,
        )

    return review


def decline_reason(proposal: ChangeSetProposal, named: set[ElementKey], action: str) -> str | None:
    """Why the boundary declines *proposal*, or ``None`` when it writes ``uuid`` values of *named* alone.

    For ``assign`` it writes a value only where none is held: an entry whose ``before`` holds one is declined; for
    ``renew`` it only replaces a held value: an entry whose ``before`` holds none is declined.
    """
    from swcraft_tools.editing.address import declared_field_at  # noqa: PLC0415 -- start-up: the editing engine loads for `swcraft uuid` alone

    for entry in proposal.delta:
        stated: Mapping[str, Any] = entry.to_json()
        address: Mapping[str, Any] = stated["address"]
        where = f"{address['layer']}:{address.get('element')}"
        if (address["layer"], address.get("element")) not in named:
            return f"the change set would change {where}, which the command did not name"
        declared = declared_field_at(entry.address.layer, entry.address.path) if entry.address.path else None
        if declared is None or declared.name != UUID_FIELD:
            return f"the change set would change {where} beyond a `uuid` field"
        if entry.operation == "remove":
            return f"the change set would remove a `uuid` of {where}"
        if action == "assign" and stated.get("before") is not None:
            return f"the change set would replace the held `uuid` of {where}, which `assign` never does"
        if action == "renew" and stated.get("before") is None:
            return f"the change set would add a `uuid` to {where}, which `renew` never does"
    if proposal.rewritten:
        names = ", ".join(f"{rewritten.layer}:{rewritten.identity}" for rewritten in proposal.rewritten)
        return (
            f"the file of {names} cannot be edited line by line and would be written whole, losing its comments "
            "and layout; add the `uuid` there by hand, or rewrite the file in block style and run this again"
        )
    for staged in proposal.texts:
        if staged.before is None or staged.after is None:
            return f"the file of {staged.layer}:{staged.identity} would be created or removed"
        line = _beyond_uuid_lines(staged.before, staged.after)
        if line is not None:
            return (
                f"the file of {staged.layer}:{staged.identity} would change beyond its `uuid` lines at its line "
                f"{line}, losing a comment or its layout there; set the `uuid` there by hand"
            )
    if proposal.safety.changes:
        return "the change set carries a safety change"
    return None


def _beyond_uuid_lines(before: str, after: str) -> int | None:
    """The first line of *before*, counted from 1, that *after* does not keep; ``None`` when it keeps every one.

    A line is kept when it stays, in order, byte for byte or as the same ``uuid`` key line with another value; a
    line *after* adds must be a ``uuid`` key and its plain value alone. Line ends and comments count.
    """
    kept = before.splitlines(keepends=True)
    position = 0
    for line in after.splitlines(keepends=True):
        if position < len(kept) and _same_but_the_uuid_value(kept[position], line):
            position += 1
        elif _UUID_LINE.fullmatch(line) is None:
            return position + 1
    return position + 1 if position != len(kept) else None


def _same_but_the_uuid_value(before: str, after: str) -> bool:
    """Whether *after* is *before*, or the same ``uuid`` key line with its value alone changed."""
    if before == after:
        return True
    held, written = _HELD_UUID_LINE.fullmatch(before), _HELD_UUID_LINE.fullmatch(after)
    return held is not None and written is not None and (held["key"], held["rest"]) == (written["key"], written["rest"])


def _commit(project: SwcraftProject, plan: Plan, baseline: str, action: str) -> None:
    """Send *plan* as one change set stating *baseline*; print the outcome, exit 1 unless it committed."""
    from swcraft_tools.editing.engine import HostChannel, handle_request  # noqa: PLC0415 -- start-up: the editing engine loads for `swcraft uuid` alone

    declined: list[str] = []
    request = {
        "operation": "change_set",
        "baseline": baseline,
        "intent": f"swcraft uuid {action}",
        "operations": plan.operations,
    }
    response = handle_request(
        request,
        project=project,
        host=HostChannel(
            review=uuid_boundary(plan.named, declined, action),
            notes=lambda note: print(f"Note: {note}", file=sys.stderr),
        ),
    )
    if "error" in response:
        if response["error"] == "stale-baseline":
            _fail("the model changed while the command ran (stale-baseline); nothing was written. Run it again.")
        _fail(f"{response['error']}: {response.get('message', '')} Nothing was written.")
    if response.get("status") != "committed":
        reason = declined[0] if declined else f"the change set ended {response.get('status')!r}"
        _fail(f"{reason}. Nothing was written.")
    verb = "Assigned" if action == "assign" else "Renewed"
    print(f"{verb} {plan.values} UUID(s) in {len(plan.named)} element(s):")
    _print_elements(plan.named)
