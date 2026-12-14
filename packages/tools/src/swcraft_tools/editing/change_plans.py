"""The change plans of one server process: their items, their order and the size rule.

A :class:`PlanBook` keeps the plans a user approved, in memory. It does no I/O and
asks nobody: a caller asks the user inside :meth:`PlanBook.stating` or
:meth:`PlanBook.closing`, and carries out an item inside :meth:`PlanBook.claim`. Each
is a context manager that releases what it holds on every exit, and none holds the
book's lock while its body runs, so a waiting user blocks no other plan.

Two refusals, both with a sentence that says what to send next:
:class:`PlanStatementRefused` for a plan that is not well stated, and
:class:`PlanRequired` for a change set that needs a plan, or that comes out of order.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Literal

from swcraft_tools.editing.address import Address, AddressError, ScopeEntry
from swcraft_tools.editing.plan_review import (
    SENTENCE_LIMIT,
    TITLE_LIMIT,
    PlannedItem,
    ReviewLimit,
    StatedPlan,
    element_key,
)
from swcraft_tools.editing.protocol import ChangeOperation, RemoveOperation
from swcraft_tools.editing.registry import Registry
from swcraft_tools.editing.review import flatten, is_flat, render_address

__all__ = [
    "MAX_ITEMS",
    "MAX_PLAN_ELEMENTS",
    "PLAN_ID_PATTERN",
    "ItemClaim",
    "ItemEnd",
    "ItemOutcome",
    "ItemState",
    "PlanBook",
    "PlanClosure",
    "PlanProgress",
    "PlanQuestion",
    "PlanRequired",
    "PlanStatementRefused",
    "StopQuestion",
    "elements_outside_scope",
    "is_item_token",
    "item_note",
    "read_plan",
    "require_size",
    "what_next",
]

#: How many items one plan may have: the user answers for the whole list. ``reviewCore.ts``'s ``PLAN_ITEMS_MAX``
#: is the same bound.
MAX_ITEMS = 20

#: How many elements all items of one plan may name together, counted as listed.
MAX_PLAN_ELEMENTS = 500

#: How long an element's name may be, as a review quotes it: longer, and the review would cut it.
_NAME_LIMIT = 200

#: How much of a reference the client sent is shown back in a refusal.
_ECHO_LIMIT = 80

_REASON_CASES = "one rename with its references, or one import_component request"

#: ``pl-<UTC compact timestamp>-<6 hex>``, the form of a change set's id with a prefix of its own.
PLAN_ID_PATTERN = re.compile(r"^pl-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}$")

ItemState = Literal["committed", "in_review", "open"]

#: How the change set of an item that stays open ended: at the review, unshown because it was too long to
#: show, or before the review by a refusal or a fault.
ItemEnd = Literal["reviewed", "unshown", "refused"]

#: Why a plan is closed.
PlanClosure = Literal["finished", "stopped", "replaced", "fault"]


class PlanStatementRefused(ValueError):
    """A plan whose statement breaks a bound or a rule; the message says what to change."""


class PlanRequired(ValueError):
    """A change set that needs a plan, or a plan reference that cannot be used now; ``addresses`` may be empty."""

    def __init__(self, message: str, addresses: Iterable[Address] = ()) -> None:
        super().__init__(message)
        self.addresses = tuple(addresses)


class ItemOutcome(Enum):
    """What became of the change set that carries out an item."""

    #: Every file is written, whatever happened after the last one.
    COMMITTED = "committed"
    #: No file was written: the item is open again.
    NOT_APPLIED = "not-applied"
    #: Writing has begun. Left standing, it means that the model may be partly changed.
    PARTLY_APPLIED = "partly-applied"
    #: The user stopped the plan; nothing was written.
    STOPPED = "stopped"


_FINAL_OUTCOMES = (ItemOutcome.COMMITTED, ItemOutcome.STOPPED)


@dataclass(frozen=True)
class PlanProgress:
    """How far a plan was at one moment."""

    plan_id: str
    plan: StatedPlan
    states: tuple[ItemState, ...]
    closed: PlanClosure | None = None

    @property
    def committed(self) -> int:
        """How many items are in the model."""
        return self.states.count("committed")

    @property
    def in_review(self) -> int | None:
        """The number of the item in review, from 1, or ``None``."""
        return self.states.index("in_review") + 1 if "in_review" in self.states else None

    @property
    def next_item(self) -> str | None:
        """The token of the first item that is not committed, or ``None`` for a closed plan."""
        return None if self.closed is not None else _token(self.plan_id, self.committed + 1)


@dataclass
class _Plan:
    """One approved plan, changed only under the book's lock."""

    plan_id: str
    stated: StatedPlan
    committed: int = 0
    in_review: bool = False
    asked: bool = False
    closed: PlanClosure | None = None
    successor: str | None = None

    @property
    def current(self) -> int:
        """The number of the item that is next, from 1."""
        return self.committed + 1

    @property
    def token(self) -> str:
        return _token(self.plan_id, self.current)

    @property
    def left(self) -> tuple[PlannedItem, ...]:
        """The items that are not committed, none for a closed plan."""
        return () if self.closed is not None else self.stated.items[self.committed :]

    def progress(self) -> PlanProgress:
        states: list[ItemState] = ["committed"] * self.committed
        states.extend(["open"] * (len(self.stated.items) - self.committed))
        if self.in_review:
            states[self.committed] = "in_review"
        return PlanProgress(self.plan_id, self.stated, tuple(states), self.closed)


@dataclass(eq=False)
class PlanQuestion:
    """A plan the user is being asked to approve.

    Attributes:
        progress: the plan as it starts. It has its id before the answer, for the question's record.
        replaced: the open plan this one takes the place of when it is approved.
        is_approved: the answer; set it inside :meth:`PlanBook.stating`, which applies it when it ends.
    """

    progress: PlanProgress
    replaced: PlanProgress | None
    is_approved: bool = False


@dataclass(eq=False)
class StopQuestion:
    """An open plan the user is being asked to stop.

    Attributes:
        progress: the plan; once the question has ended, as the answer left it.
        is_stopped: the answer; set it inside :meth:`PlanBook.closing`, which applies it when it ends.
    """

    progress: PlanProgress
    is_stopped: bool = False


@dataclass(eq=False)
class ItemClaim:
    """The current item of a plan, held by one change set.

    Attributes:
        progress: the plan with this item in review; once the claim has ended, the plan as it was settled.
        outcome: what was stated last; the claim settles the item from it when it ends.
        is_unshown: the review was too long to show, so nobody was asked.
    """

    progress: PlanProgress
    number: int
    outcome: ItemOutcome = ItemOutcome.NOT_APPLIED
    is_unshown: bool = False
    _is_over: bool = field(default=False, repr=False)

    @property
    def item(self) -> PlannedItem:
        return self.progress.plan.items[self.number - 1]

    def state(self, outcome: ItemOutcome) -> None:
        """State the outcome so far; the last one counts.

        Raises:
            RuntimeError: the claim has ended, or the item is already committed or stopped.
        """
        if self._is_over:
            raise RuntimeError("the claim has ended; its item is settled")
        if self.outcome in _FINAL_OUTCOMES and outcome is not self.outcome:
            raise RuntimeError(f"an item that is {self.outcome.value} cannot become {outcome.value}")
        self.outcome = outcome


class PlanBook:
    """The plans approved in this process, open and closed. Safe to share between threads.

    Attributes:
        limit: how large a change set may be without a plan.
    """

    def __init__(self, limit: ReviewLimit) -> None:
        self.limit = limit
        self._lock = threading.Lock()
        self._plans: dict[str, _Plan] = {}
        #: The stated plans the user is being asked to approve, by the id each would get.
        self._asking: dict[str, StatedPlan] = {}

    def progress(self, reference: str) -> PlanProgress | None:
        """Return how far the plan of *reference*, a plan's id or an item's token, is; ``None`` for an unknown one."""
        with self._lock:
            plan = self._plans.get(_plan_id_of(reference))
            return None if plan is None else plan.progress()

    @contextmanager
    def stating(self, plan: StatedPlan, replaces: str | None = None) -> Iterator[PlanQuestion]:
        """Hold *plan* while the user is asked about it, and open it at the end if ``is_approved`` was set.

        The plan *replaces* names accepts no token meanwhile, and goes on as it was without an approval.

        Raises:
            PlanRequired: the plan to replace is not open, is being asked about, or has an item in review; or
                *plan* names an element that another plan, open or being asked about, still has to change.
        """
        with self._lock:
            replaced = None if replaces is None else self._askable(replaces, "replaces")
            self._require_free(plan, replaced)
            new = _Plan(self._new_id(), plan)
            question = PlanQuestion(new.progress(), None if replaced is None else replaced.progress())
            self._asking[new.plan_id] = plan
            if replaced is not None:
                replaced.asked = True
        try:
            yield question
        finally:
            with self._lock:
                del self._asking[new.plan_id]
                if question.is_approved:
                    self._plans[new.plan_id] = new
                if replaced is not None:
                    replaced.asked = False
                    if question.is_approved:
                        replaced.closed, replaced.successor = "replaced", new.plan_id

    @contextmanager
    def closing(self, plan_id: str) -> Iterator[StopQuestion]:
        """Hold a plan while the user is asked whether to stop it, and close it if ``is_stopped`` was set.

        Raises:
            PlanRequired: the plan is not open, is being asked about, or has an item in review.
        """
        with self._lock:
            plan = self._askable(plan_id, "close")
            question = StopQuestion(plan.progress())
            plan.asked = True
        try:
            yield question
        finally:
            with self._lock:
                plan.asked = False
                if question.is_stopped:
                    plan.closed = "stopped"
                question.progress = plan.progress()

    @contextmanager
    def claim(self, token: str) -> Iterator[ItemClaim]:
        """Hold the item *token* names until the block ends, then settle it.

        It is settled from the outcome stated on the claim and from nothing else: without one the
        item is open again, whatever exception leaves the block, or none.

        Raises:
            PlanRequired: *token* is not the current item of an open plan, or the item is in review.
        """
        with self._lock:
            plan = self._claimable(token)
            plan.in_review = True
            claim = ItemClaim(plan.progress(), plan.current)
        try:
            yield claim
        finally:
            with self._lock:
                claim._is_over = True
                plan.in_review = False
                _settle(plan, claim.outcome)
                claim.progress = plan.progress()

    def require_unreserved(self, addresses: Iterable[Address]) -> None:
        """Refuse a change set without a token if an open plan still has to change one of *addresses*.

        Raises:
            PlanRequired: one belongs to an item that is not committed; the current token is named.
        """
        touched = list(addresses)
        with self._lock:
            for plan in self._plans.values():
                reserved = _held_by(plan.left, touched)
                if reserved:
                    raise PlanRequired(_reserved_message(plan, reserved), reserved)

    def _require_free(self, stated: StatedPlan, replaced: _Plan | None) -> None:
        """Refuse a stated plan if a plan other than *replaced* still has to change one of its elements."""
        named = [element for item in stated.items for element in item.elements]
        for plan_id, asked in self._asking.items():
            reserved = _held_by(asked.items, named)
            if reserved:
                raise PlanRequired(
                    f"{_first_of(reserved)}: named by plan {plan_id}, which the user is being asked to approve. "
                    f"{_WHILE_ASKED}",
                    reserved,
                )
        for plan in self._plans.values():
            reserved = [] if plan is replaced else _held_by(plan.left, named)
            if reserved:
                raise PlanRequired(_overlap_message(plan, reserved, is_replacing=replaced is not None), reserved)

    def _new_id(self) -> str:
        """Return an id no plan has, open, closed or being asked about: ``pl-<UTC compact timestamp>-<6 hex>``."""
        while True:
            plan_id = f"pl-{datetime.now(tz=UTC):%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"
            if plan_id not in self._plans and plan_id not in self._asking:
                return plan_id

    def _askable(self, plan_id: str, argument: Literal["replaces", "close"]) -> _Plan:
        """Return the open plan *plan_id* names, when its user may be asked about it now."""
        plan = self._plans.get(plan_id)
        if plan is None:
            known = self._plans.get(_plan_id_of(plan_id))
            if known is not None:
                raise PlanRequired(
                    f"`{argument}` takes the id of a plan and not an item: send "
                    f'{argument}: "{self._latest(known).plan_id}".'
                )
            raise PlanRequired(f"There is no plan {_echo(plan_id)} here. {_NOT_OPEN[argument]}")
        latest = self._latest(plan)
        if latest.closed is not None:
            raise PlanRequired(f"Plan {latest.plan_id} is already closed. {_NOT_OPEN[argument]}")
        if latest is not plan:
            raise PlanRequired(
                f"Plan {plan.plan_id} was replaced by plan {latest.plan_id}, which is open. Send "
                f'{argument}: "{latest.plan_id}".'
            )
        if plan.in_review or plan.asked:
            raise PlanRequired(_busy_message(plan))
        return plan

    def _latest(self, plan: _Plan) -> _Plan:
        """Return *plan*, or the last of the plans that replaced it one after the other."""
        while plan.successor is not None:
            plan = self._plans[plan.successor]
        return plan

    def _claimable(self, token: str) -> _Plan:
        """Return the plan whose current item *token* names, when a change set may carry it out now."""
        plan = self._plans.get(_plan_id_of(token))
        if plan is None and not is_item_token(token):
            raise PlanRequired(
                f"There is no plan item {_echo(token)}. Send this change set again without plan_item; only a change "
                "over the limit needs change_plan."
            )
        if plan is None:
            raise PlanRequired(
                f"There is no plan item {_echo(token)} here. Send a small change set again without plan_item; for a "
                "large one call change_plan to state a plan for the work that is left."
            )
        if plan.closed is not None:
            raise PlanRequired(self._closed_message(plan))
        if plan.in_review or plan.asked:
            raise PlanRequired(_busy_message(plan))
        if token == plan.token:
            return plan
        send = f'Send plan_item: "{plan.token}" next.'
        numbers = {_token(plan.plan_id, number): number for number in range(1, len(plan.stated.items) + 1)}
        number = numbers.get(token)
        if number is None:
            raise PlanRequired(f"The plan has no item {_echo(token)}. {send}")
        if number < plan.current:
            raise PlanRequired(f"Item {number} of the plan is already in the model. {send}")
        raise PlanRequired(f"Item {number} cannot start before item {plan.current} is committed. {send}")

    def _closed_message(self, plan: _Plan) -> str:
        """Say why a token of the closed *plan* is refused, and what to do instead."""
        if plan.closed == "finished":
            return (
                f"Every item of plan {plan.plan_id} is in the model. Send a further small change set without "
                "plan_item, or call change_plan to state a new plan."
            )
        if plan.closed == "stopped":
            return (
                f"The user stopped plan {plan.plan_id}. Do nothing more of it unless the user asks; then call "
                "change_plan to state a new plan."
            )
        if plan.closed == "fault":
            return (
                f"Plan {plan.plan_id} was closed by a fault while files were written, so the model may be partly "
                "changed. Ask the user to inspect the model, then call change_plan to state a plan for the rest."
            )
        latest = self._latest(plan)
        if latest.closed is not None:
            return f"Plan {plan.plan_id} was replaced. {self._closed_message(latest)}"
        return f'Plan {plan.plan_id} was replaced by a new plan. Send plan_item: "{latest.token}" next.'


#: What to do where a plan to be replaced or stopped is not open.
_NOT_OPEN = {
    "replaces": "Call change_plan without `replaces` to state the plan for the work that is left.",
    "close": "There is nothing to stop.",
}


def what_next(progress: PlanProgress) -> str:
    """Say what the client does now with the plan of *progress*, in a sentence or two."""
    number, total = progress.committed + 1, len(progress.plan.items)
    if progress.closed is None:
        title = json.dumps(progress.plan.items[number - 1].title, ensure_ascii=False)
        return f'Send the change set of item {number} of {total}, {title}, with plan_item: "{progress.next_item}".'
    if progress.closed == "finished":
        return "Every item is in the model and the plan is finished. Tell the user what was done."
    if progress.closed == "stopped":
        return (
            f"The user stopped the plan: {progress.committed} of {total} items are in the model and stay there. Do "
            "nothing more of the plan unless the user asks."
        )
    if progress.closed == "replaced":
        return "The plan was replaced by a new one."
    return (
        f"The plan is closed: a fault ended item {number} while files were written, so the model may be partly "
        "changed. Ask the user to inspect the model before any further change."
    )


def item_note(number: int, progress: PlanProgress, end: ItemEnd) -> str:
    """Say what became of item *number*, whose change set ended in *end*, and what comes next at *progress*."""
    total = len(progress.plan.items)
    if progress.committed >= number:
        return f"Item {number} of {total} of plan {progress.plan_id} is committed. {what_next(progress)}"
    if progress.closed is not None:
        return f"Item {number} of {total} of plan {progress.plan_id} is not committed. {what_next(progress)}"
    stays_open = f"Item {number} of {total} of plan {progress.plan_id} stays open: this change set wrote nothing."
    if end == "unshown":
        return (
            f"{stays_open} Nobody was asked, because it is too long for a question in the chat, so do not send it "
            f'again as it is. Call change_plan with replaces: "{progress.plan_id}" and divide the item into smaller '
            "ones, or tell the user to review in VS Code, which shows every value whole."
        )
    if end == "refused":
        return (
            f"{stays_open} It was refused or failed: correct it first. {what_next(progress)} If the plan no longer "
            f'fits the model, call change_plan instead: with replaces: "{progress.plan_id}" and only the items that '
            f'are left, or with close: "{progress.plan_id}" if nothing is left.'
        )
    return (
        f"{stays_open} If the user rejected it, ask what to change first; if there is no valid answer, tell the "
        f"user why, as the note before this one says. {what_next(progress)}"
    )


def read_plan(intent: Any, items: Any, *, limit: ReviewLimit | None, registry: Registry) -> StatedPlan:
    """Return the plan a client states, every bound held: nothing is cut, as the user answers for all of it.

    An element is ``{"layer", "element"}`` and need not exist in the model. Without a *limit* an item may
    name any number of elements.

    Raises:
        PlanStatementRefused: the first thing that is wrong, with the item it is in.
    """
    stated_intent = _line(intent, "`intent`", SENTENCE_LIMIT)
    if not isinstance(items, list) or not items:
        raise PlanStatementRefused("`items` is a list of at least one item, each with a `title` and its `elements`.")
    if len(items) > MAX_ITEMS:
        raise PlanStatementRefused(
            f"The plan has {len(items)} items and may have {MAX_ITEMS}: state the first part now, and the rest as a "
            "plan of its own afterwards."
        )
    read = tuple(_read_item(item, f"Item {number}", limit, registry) for number, item in enumerate(items, start=1))
    named = sum(len(item.elements) for item in read)
    if named > MAX_PLAN_ELEMENTS:
        # What one rename or one import touches cannot be divided, so its item names less.
        way_on = (
            "in an item with a `whole_reason` name only its main elements, for a rename the old and the new one; the "
            "item's review lists every other element it changes."
            if any(item.whole_reason is not None for item in read)
            else "state the first part now, and the rest as a plan of its own afterwards."
        )
        raise PlanStatementRefused(f"The plan names {named} elements and may name {MAX_PLAN_ELEMENTS}: {way_on}")
    return StatedPlan(stated_intent, read)


def is_item_token(text: str) -> bool:
    """Return whether *text* has the form of an item's token, whatever plan it names."""
    plan_id, _, number = text.partition("/")
    return PLAN_ID_PATTERN.fullmatch(plan_id) is not None and re.fullmatch(r"[0-9]{1,2}", number) is not None


def elements_outside_scope(plan: StatedPlan, scope: Sequence[ScopeEntry]) -> tuple[Address, ...]:
    """Return the elements of *plan* that no entry of the approved *scope* addresses, whole or in part."""
    layers = {entry.address.layer for entry in scope if entry.address.element is None}
    elements = {element_key(entry.address) for entry in scope}
    named = dict.fromkeys(element for item in plan.items for element in item.elements)
    return tuple(element for element in named if element.layer not in layers and element_key(element) not in elements)


def require_size(operations: Sequence[ChangeOperation], limit: ReviewLimit, claim: ItemClaim | None = None) -> None:
    """Hold the size rule over the *operations* the client itself stated, never over the server's rows.

    *claim* is the item they carry out; one that states a ``whole_reason`` is free of the rule.

    Raises:
        PlanRequired: they are over *limit*; the message names the way on.
    """
    if not _exceeds(operations, limit) or (claim is not None and claim.item.whole_reason is not None):
        return
    size = f"{_elements_of(operations)} elements with {len(operations)} operations"
    bound = f"{limit.elements} elements and {limit.operations} operations"
    if claim is None:
        message = (
            f"This change set addresses {size}; without a plan it may have at most {bound}. Call change_plan first, "
            "with items of at most that size in dependency order. One item may be larger if it gives a whole_reason: "
            f"{_REASON_CASES}."
        )
    else:
        message = (
            f"This change set addresses {size}; item {claim.number} may have at most {bound}. Send only what the item "
            f'names, or call change_plan with replaces: "{claim.progress.plan_id}" and divide the item. It may be '
            f"larger if it gives a whole_reason: {_REASON_CASES}."
        )
    if _is_large_by_removals(operations, limit):
        message += (
            " To remove a component with all that refers to it, no plan is needed: send the one `remove` of the "
            "component with with_dependents: true, and no operation for its referrers."
        )
    raise PlanRequired(message)


def _read_item(item: Any, name: str, limit: ReviewLimit | None, registry: Registry) -> PlannedItem:
    if not isinstance(item, dict) or not {"title", "elements"} <= set(item) <= {"title", "elements", "whole_reason"}:
        raise PlanStatementRefused(
            f"{name} is an object with a `title`, its `elements` and, only where it cannot be divided, a "
            "`whole_reason`, and with no other key."
        )
    title = _line(item["title"], f"{name}: `title`", TITLE_LIMIT)
    stated = item["elements"]
    if not isinstance(stated, list) or not stated:
        raise PlanStatementRefused(
            f'{name}: `elements` is a list of at least one {{"layer": ..., "element": ...}} that the item changes.'
        )
    elements = tuple(_read_element(element, name, registry) for element in stated)
    reason = item.get("whole_reason")
    if reason is not None:
        reason = _line(reason, f"{name}: `whole_reason`", SENTENCE_LIMIT)
    distinct = len(set(elements))
    if limit is not None and reason is None and distinct > limit.elements:
        raise PlanStatementRefused(
            f"{name} names {distinct} elements and may name {limit.elements}: divide it into more items, or give it a "
            f"`whole_reason` if it is {_REASON_CASES}."
        )
    return PlannedItem(title, elements, reason)


def _read_element(element: Any, name: str, registry: Registry) -> Address:
    if not isinstance(element, dict) or set(element) != {"layer", "element"}:
        raise PlanStatementRefused(
            f'{name}: an element is {{"layer": ..., "element": ...}} with no other key; a plan names whole elements.'
        )
    layer, identity = element["layer"], element["element"]
    if layer not in registry.layer_names:
        raise PlanStatementRefused(
            f"{name}: there is no layer {_echo(layer)}. The layers are {', '.join(registry.layer_names)}."
        )
    _line(identity, f"{name}: an `element`", _NAME_LIMIT)
    if len(json.dumps(identity, ensure_ascii=False)) > _NAME_LIMIT:
        raise PlanStatementRefused(f"{name}: an `element` is longer than {_NAME_LIMIT} characters when it is quoted.")
    try:
        return Address(layer, identity)
    except AddressError as malformed:
        raise PlanStatementRefused(
            f"{name}: {_echo(identity)} is not the name of an element: it holds a '/' or a '\\', or is '.' or '..'."
        ) from malformed


def _line(value: Any, name: str, limit: int) -> str:
    """Return *value* as the user will see it whole: one line of text, not blank and not over *limit* characters."""
    if not isinstance(value, str) or not value.strip() or not is_flat(value):
        raise PlanStatementRefused(f"{name} is one line of text, not empty and without control characters.")
    if len(value) > limit:
        raise PlanStatementRefused(f"{name} has {len(value)} characters and may have {limit}: shorten it.")
    return value


def _settle(plan: _Plan, outcome: ItemOutcome) -> None:
    """Move *plan* on after its current item ended in *outcome*."""
    if outcome is ItemOutcome.COMMITTED:
        plan.committed += 1
        if plan.committed == len(plan.stated.items):
            plan.closed = "finished"
    elif outcome is ItemOutcome.STOPPED:
        plan.closed = "stopped"
    elif outcome is ItemOutcome.PARTLY_APPLIED:
        plan.closed = "fault"


#: What a client does while a question is open. The second half is for a question that was lost, which only the
#: end of the process takes back.
_WHILE_ASKED = (
    "Do not send this again now: tell the user to answer the open review, and end your turn. If the user sees no "
    "question, the SWCraft server must be restarted; its plans end with it."
)


def _busy_message(plan: _Plan) -> str:
    """Say what a plan that takes nothing now is waiting for."""
    if plan.asked:
        return f"The user is being asked about plan {plan.plan_id} as a whole. {_WHILE_ASKED}"
    return f"Item {plan.current} of plan {plan.plan_id} is in review. {_WHILE_ASKED}"


def _held_by(items: Iterable[PlannedItem], addresses: Iterable[Address]) -> list[Address]:
    """Return the distinct elements of *addresses* that one of *items* names, whatever their paths."""
    held = {element_key(element) for item in items for element in item.elements}
    elements = dict.fromkeys(Address(*element_key(address)) for address in addresses)
    return [element for element in elements if element_key(element) in held]


def _first_of(reserved: Sequence[Address]) -> str:
    more = f" and {len(reserved) - 1} more" if len(reserved) > 1 else ""
    return f"{render_address(reserved[0])}{more}"


def _overlap_message(plan: _Plan, reserved: Sequence[Address], *, is_replacing: bool) -> str:
    """Say why a stated plan may not name *reserved*, which *plan* still has to change, and both ways on."""
    belongs = f"{_first_of(reserved)}: changed by an item of the open plan {plan.plan_id}."
    if plan.in_review or plan.asked:
        return f"{belongs} {_busy_message(plan)}"
    if is_replacing:
        return (
            f'{belongs} Leave these elements out, or call change_plan with close: "{plan.plan_id}" first to ask the '
            "user to stop that plan."
        )
    return (
        f'{belongs} If the new plan takes its place, send it again with replaces: "{plan.plan_id}"; otherwise leave '
        "these elements out."
    )


def _reserved_message(plan: _Plan, reserved: Sequence[Address]) -> str:
    """Say why a change set without a token may not touch *reserved*, and what to send instead."""
    belongs = f"{_first_of(reserved)}: changed by an item of the open plan {plan.plan_id}."
    if plan.in_review or plan.asked:
        return f"{belongs} {_busy_message(plan)}"
    return (
        f'{belongs} Send plan_item: "{plan.token}" with the change set that carries out item {plan.current}. If the '
        f'plan was left behind, call change_plan with close: "{plan.plan_id}" to ask the user to stop it.'
    )


def _exceeds(operations: Sequence[ChangeOperation], limit: ReviewLimit) -> bool:
    return _elements_of(operations) > limit.elements or len(operations) > limit.operations


def _elements_of(operations: Sequence[ChangeOperation]) -> int:
    return len({element_key(operation.address) for operation in operations})


def _is_large_by_removals(operations: Sequence[ChangeOperation], limit: ReviewLimit) -> bool:
    """Return whether the change set removes a component and would fit if it left the other removals to the server."""
    removed = [operation for operation in operations if _removes_component(operation)]
    rest = [operation for operation in operations if not isinstance(operation, RemoveOperation)]
    return bool(removed) and not _exceeds([*removed, *rest], limit)


def _removes_component(operation: ChangeOperation) -> bool:
    return isinstance(operation, RemoveOperation) and operation.address.layer == "swc" and not operation.address.path


def _token(plan_id: str, number: int) -> str:
    return f"{plan_id}/{number}"


def _plan_id_of(reference: str) -> str:
    return reference.partition("/")[0]


def _echo(text: object) -> str:
    """Quote what the client sent on one bounded line."""
    return f"'{flatten(text, _ECHO_LIMIT)}'"
