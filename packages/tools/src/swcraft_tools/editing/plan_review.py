"""The review texts of a change plan: the plan, one of its items, and *Stop this plan?*.

Plain values in, text out: no I/O, and nothing here knows how a plan is kept or
when it is asked about. An item's text is :func:`~swcraft_tools.editing.review.delta_review`'s
own, with the item's lines added, so the delta reads the same in and out of a plan.

Every piece the client wrote (the intent, a title, a reason, an element's name) is
flattened and bounded, and stands behind words of the renderer's own, so none of it
can open a line.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from swcraft_tools.editing.address import Address
from swcraft_tools.editing.review import (
    DEFAULT_VALUE_BUDGET,
    DeltaReview,
    ReviewContext,
    delta_review,
    flatten,
    render_address,
)

if TYPE_CHECKING:  # both import this module
    from swcraft_tools.editing.change_plans import PlanProgress
    from swcraft_tools.editing.engine import ChangeSetProposal

__all__ = [
    "SENTENCE_LIMIT",
    "TITLE_LIMIT",
    "PlannedItem",
    "ReviewLimit",
    "StatedPlan",
    "change_set_review",
    "element_key",
    "plan_review",
    "render_stop_review",
]

#: How long the plan's intent and an item's reason may be, as a change set's intent. ``reviewCore.ts``'s
#: ``PLAN_TITLE_LIMIT`` is the same bound.
SENTENCE_LIMIT = 200

#: How long an item's title may be. ``reviewCore.ts``'s ``ITEM_TITLE_LIMIT`` is the same bound.
TITLE_LIMIT = 120

#: How long one element may be: its layer and the longest identity an address shows.
_ELEMENT_LIMIT = 300


@dataclass(frozen=True)
class ReviewLimit:
    """How much one change set may hold before it needs a plan, or a reason inside one."""

    elements: int = 10
    operations: int = 30


@dataclass(frozen=True)
class PlannedItem:
    """One item as the client stated it: its title, the elements it names and why it is not divided, if it says so."""

    title: str
    elements: tuple[Address, ...]
    whole_reason: str | None = None


@dataclass(frozen=True)
class StatedPlan:
    """A plan as the client stated it."""

    intent: str
    items: tuple[PlannedItem, ...]


def element_key(address: Address) -> tuple[str, str | None]:
    """Return the key of the element *address* stands in, whatever its path."""
    return address.layer, address.element


def plan_review(plan: StatedPlan, limit: ReviewLimit, replaced: PlanProgress | None = None) -> DeltaReview:
    """Return the question that approves *plan* as a whole: every item with every element it names.

    An item that gives a reason for its size is a warning above the list. *replaced* is the open plan
    that an approval closes; its intent is quoted, so it cannot answer for the count after it.
    """
    lines = [
        "Review this plan before any work on it starts.",
        "",
        f"Intent: {flatten(plan.intent, SENTENCE_LIMIT)}",
        *_replaces_line(replaced),
        "",
        "Approving the plan changes nothing in the model. Each item is proposed later as a change set of its own,",
        "with its exact delta, and needs an approval of its own. What is committed stays if the plan is stopped.",
        "",
    ]
    warnings = [
        line for number, item in enumerate(plan.items, start=1) for line in _size_warning(item, f"item {number}", limit)
    ]
    span = (len(lines), len(lines) + len(warnings)) if warnings else None
    if warnings:
        lines.extend([*warnings, ""])
    named = {element_key(element) for item in plan.items for element in item.elements}
    total = _count(len(plan.items), "item")
    lines.append(f"The plan ({total}, {_count(len(named), 'element')}):")
    for number, item in enumerate(plan.items, start=1):
        lines.extend(["", f"  {_item_line(number, item)}"])
        lines.extend(f"    - {_element(element)}" for element in item.elements)
    lines.extend(["", f"Nothing has been applied yet and the model is byte-identical. Approve this plan of {total}?"])
    return DeltaReview("\n".join(lines), span)


def change_set_review(
    proposal: ChangeSetProposal, limit: ReviewLimit, *, value_budget: int | None = DEFAULT_VALUE_BUDGET
) -> DeltaReview:
    """Return the first question of *proposal*: its exact delta, below the item's place in its plan if it has one.

    A change set that does not match the elements the item names is a warning, not a refusal: the
    user decides. Its lines stand in one block with the size and the file rewrite warnings. *value_budget*
    is :func:`~swcraft_tools.editing.review.delta_review`'s.

    Raises:
        ValueError: the proposal's plan has no item in review.
    """
    if proposal.plan is None:
        return delta_review(proposal, value_budget=value_budget)
    plan, number = proposal.plan.plan, proposal.plan.in_review
    if number is None:
        raise ValueError(f"plan {proposal.plan.plan_id} has no item in review")
    item = plan.items[number - 1]
    mismatch = _mismatch_warning(proposal, plan, number)
    exact = f"The change set touches exactly the {_count(len(_keys(item)), 'element')} this item names."
    context = ReviewContext(
        heading=(
            f"Plan: {flatten(plan.intent, SENTENCE_LIMIT)}",
            f"Item {number} of {len(plan.items)}: {flatten(item.title, TITLE_LIMIT)}",
        ),
        warnings=(*_size_warning(item, "this item", limit), *mismatch),
        remark="" if mismatch else exact,
    )
    return delta_review(proposal, context, value_budget=value_budget)


def render_stop_review(plan: StatedPlan, committed: int) -> str:
    """Return the question whether to stop *plan*, whose first *committed* items are in the model.

    Raises:
        ValueError: every item is committed, so there is nothing left to stop.
    """
    total = len(plan.items)
    if not 0 <= committed < total:
        raise ValueError(f"a plan of {total} item(s) with {committed} committed has nothing to stop")
    numbered = [f"  {_item_line(number, item)}" for number, item in enumerate(plan.items, start=1)]
    return "\n".join(
        [
            "The assistant asks whether to stop this plan.",
            "",
            f"Plan: {flatten(plan.intent, SENTENCE_LIMIT)}",
            "",
            f"Done, in the model ({committed} of {_count(total, 'item')}):",
            *(numbered[:committed] or ["  (none)"]),
            "",
            f"Not done, dropped if you stop ({total - committed} of {_count(total, 'item')}):",
            *numbered[committed:],
            "",
            "Stopping takes nothing out of the model: what is committed stays.",
            f"If you keep the plan, it stays open and the assistant can go on with item {committed + 1}.",
            "",
            "The model is not changed by either answer. Stop this plan?",
        ]
    )


def _replaces_line(replaced: PlanProgress | None) -> list[str]:
    if replaced is None:
        return []
    intent = json.dumps(flatten(replaced.plan.intent, SENTENCE_LIMIT), ensure_ascii=False)
    return [f"Replaces: {intent}, {replaced.committed} of {_count(len(replaced.plan.items), 'item')} committed"]


def _size_warning(item: PlannedItem, name: str, limit: ReviewLimit) -> list[str]:
    """Return the warning of an item that states why it is not divided, or nothing.

    It says what the item is free of and how many elements it names, never that it is over the limit: the
    reason may be there for the operations, which no plan counts.
    """
    if item.whole_reason is None:
        return []
    return [
        f"WARNING: {name} is not held to the usual limit of {limit.elements} elements or "
        f"{limit.operations} operations; it names {_count(len(_keys(item)), 'element')}.",
        f"  The assistant's reason for not dividing it: {flatten(item.whole_reason, SENTENCE_LIMIT)}",
    ]


def _mismatch_warning(proposal: ChangeSetProposal, plan: StatedPlan, number: int) -> list[str]:
    """Warn of what the delta touches beyond the elements item *number* names and what it leaves out, if anything.

    Each element is listed, with the items it belongs to: one answer approves them all. Its name ends the
    line, so it cannot answer for the words before it.
    """
    named = _keys(plan.items[number - 1])
    touched = {element_key(entry.address): entry.address for entry in proposal.delta}
    extra = [address for key, address in touched.items() if key not in named]
    missing = [address for key, address in named.items() if key not in touched]
    if not extra and not missing:
        return []
    parts = []
    if extra:
        parts.append(f"changes {_count(len(extra), 'element')} the item does not name")
    if missing:
        parts.append(f"leaves out {_count(len(missing), 'element')} the item names")
    lines = [f"WARNING: this change set does not match item {number} of the plan: it {' and '.join(parts)}."]
    for address in extra:
        owners = [
            str(position) for position, item in enumerate(plan.items, start=1) if element_key(address) in _keys(item)
        ]
        owner = f"item{'' if len(owners) == 1 else 's'} {' and '.join(owners)}" if owners else "no item of the plan"
        lines.append(f"  - changed here, but belongs to {owner}: {_element(address)}")
    lines.extend(f"  - named by this item, but not changed here: {_element(address)}" for address in missing)
    return lines


def _keys(item: PlannedItem) -> dict[tuple[str, str | None], Address]:
    """Return the distinct elements *item* names, in its order."""
    return {element_key(element): element for element in item.elements}


def _element(address: Address) -> str:
    """Render the element of *address* as a review shows an address, on one line whatever its layer holds."""
    return flatten(render_address(Address(*element_key(address))), _ELEMENT_LIMIT)


def _item_line(number: int, item: PlannedItem) -> str:
    return f"Item {number}: {flatten(item.title, TITLE_LIMIT)}"


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"
