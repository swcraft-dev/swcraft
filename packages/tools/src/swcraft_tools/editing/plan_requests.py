"""The answer to a ``change_plan`` call: a plan is stated, or an open one is asked to be stopped.

:func:`handle_plan_request` is the counterpart of
:func:`~swcraft_tools.editing.engine.handle_request` for the plans a host keeps. It
changes nothing in the model and asks nobody itself: the host brings the question to a
person through a :data:`PlanBoundary`. A refusal is an ``errorResult`` and writes no
record, since nothing was asked.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Literal

from swcraft_tools.editing import registry as reg
from swcraft_tools.editing.address import AddressError
from swcraft_tools.editing.audit import plan_auditor_for, write_plan_record
from swcraft_tools.editing.authorization import UNAUTHORIZED_DELTA, parse_approved_scope
from swcraft_tools.editing.change_plans import (
    PlanProgress,
    PlanQuestion,
    PlanRequired,
    PlanStatementRefused,
    StopQuestion,
    elements_outside_scope,
    read_plan,
    what_next,
)
from swcraft_tools.editing.engine import HostChannel
from swcraft_tools.editing.passes import SCHEMA_VIOLATION, malformed_scope_violation, plan_required_violation
from swcraft_tools.editing.plan_review import StatedPlan
from swcraft_tools.editing.protocol import ErrorResult, Violation
from swcraft_tools.editing.review import render_address
from swcraft_tools.project import SwcraftProject

__all__ = ["PlanAnswer", "PlanBoundary", "handle_plan_request"]

#: What a person answered to a plan's question; ``unanswered`` without a valid answer, a no that is not theirs.
PlanAnswer = Literal["yes", "no", "unanswered"]

#: The host's way to ask: *yes* approves a new plan, or stops an open one.
PlanBoundary = Callable[[PlanQuestion | StopQuestion], PlanAnswer]

_STATE_KEYS = ("intent", "items", "replaces")

_SHAPES = (
    "Give `intent` and `items` to state a plan, with `replaces` only if it takes the place of an open one; or give "
    "`close` alone to ask the user to stop an open plan."
)

#: What the note about an unwritten record calls it.
_RECORD = "a record of the change plan"

#: The answer where no person can be asked, so no plan is kept and no change set needs one.
_STAGED_NEXT = (
    "Send the whole change as one change_set without plan_item. Nobody can be asked here, so the plan is not kept and "
    "none is needed. Do not send item by item: an item staged on its own is not in the model for the next one. The "
    "change set is validated and staged, and nothing is committed."
)

#: What ends the answer to a plan nobody approved. The part sent on its own is the user's to ask for, never the agent's.
_NOT_IN_PIECES = (
    "Do not send the same work as smaller change sets without a plan. If the user then asks for only a small part, "
    "send that part as one change set."
)


def handle_plan_request(
    request: Mapping[str, Any],
    *,
    project: SwcraftProject,
    host: HostChannel,
    ask: PlanBoundary | None = None,
    registry: reg.Registry | None = None,
) -> dict[str, Any]:
    """Answer *request*, the named arguments of one ``change_plan`` call.

    Args:
        request: ``intent``, ``items`` and optionally ``replaces``, or ``close`` alone.
        host: its ``plans`` hold the plans; without them a stated plan is answered
            ``staged``. Its approved scope bounds what a plan may name.
        ask: puts one question to a person; needed where the host keeps plans.

    Returns:
        ``{"status", "plan", "items", "next_item", "next"}``, or an ``errorResult``.
    """
    registry = reg.or_current(registry)
    # Bound as well as passed: the scope's reader and the review's rendering of an address take no registry.
    with reg.kernel_context(registry):
        try:
            if "close" in request:
                if any(key in request for key in _STATE_KEYS):
                    raise PlanStatementRefused(f"`close` stands alone in a call. {_SHAPES}")
                return _close(_plan_id(request, "close"), project, host, ask)
            if not any(key in request for key in _STATE_KEYS):
                raise PlanStatementRefused(_SHAPES)
            replaces = None if request.get("replaces") is None else _plan_id(request, "replaces")
            limit = None if host.plans is None else host.plans.limit
            plan = read_plan(request.get("intent"), request.get("items"), limit=limit, registry=registry)
            outside = _outside_scope(plan, host)
            if outside is not None:
                return _refusal(outside)
            return _state(plan, replaces, project, host, ask)
        except PlanStatementRefused as refused:
            return _refusal(Violation(error=SCHEMA_VIOLATION, message=str(refused)))
        except PlanRequired as refused:
            return _refusal(plan_required_violation(str(refused), refused.addresses))


def _plan_id(request: Mapping[str, Any], argument: Literal["replaces", "close"]) -> str:
    """Return the plan id *request* gives as *argument*; one that is no text is refused."""
    plan_id = request[argument]
    if not isinstance(plan_id, str):
        raise PlanStatementRefused(f"`{argument}` is the id of an open plan, as text.")
    return plan_id


def _refusal(violation: Violation) -> dict[str, Any]:
    return ErrorResult(primary=violation).to_json()


def _outside_scope(plan: StatedPlan, host: HostChannel) -> Violation | None:
    """Return why the approved scope refuses *plan*: it names an element outside it, or the scope cannot be read."""
    try:
        scope = parse_approved_scope(host.approved_scope)
    except AddressError as malformed:
        return malformed_scope_violation(str(malformed))
    outside = () if scope is None else elements_outside_scope(plan, scope)
    if not outside:
        return None
    named = ", ".join(render_address(address) for address in outside)
    return Violation(
        error=UNAUTHORIZED_DELTA,
        message=f"The approved scope reaches none of these elements of the plan: {named}. Ask the user for a wider "
        "scope, or state the plan without them.",
        addresses=outside,
    )


def _state(
    plan: StatedPlan, replaces: str | None, project: SwcraftProject, host: HostChannel, ask: PlanBoundary | None
) -> dict[str, Any]:
    if host.plans is None or ask is None:
        if replaces is not None:
            raise PlanRequired("There is no open plan here to replace. Call change_plan without `replaces`.")
        return _answer("staged", None, _items(plan), None, _STAGED_NEXT)
    with host.plans.stating(plan, replaces) as question:
        answer = ask(question)
        question.is_approved = answer == "yes"
    stated, replaced = question.progress, question.replaced
    auditor = plan_auditor_for(project, host.scope_id)
    if answer != "unanswered":
        write_plan_record(
            lambda: auditor.answered(stated.plan_id, plan, approved=question.is_approved), host.notes, _RECORD
        )
    if question.is_approved:
        ended = None if replaced is None else host.plans.progress(replaced.plan_id)
        if ended is not None:
            write_plan_record(lambda: auditor.closed(ended), host.notes, _RECORD)
        return _progress_answer("approved", stated, what_next(stated))
    refused = (
        f"Ask the user what to change: they did not approve the plan. Then state the plan again. {_NOT_IN_PIECES}"
        if answer == "no"
        else "Tell the user that the plan has no valid answer, so it is not approved; the note beside this answer says "
        f"why. Then stop. {_NOT_IN_PIECES} When the user is ready, state the plan again."
    )
    if replaced is not None:
        refused += f" The plan it was to replace, {replaced.plan_id}, stays open."
    return _answer("declined", None, _items(plan), None, refused)


def _close(plan_id: str, project: SwcraftProject, host: HostChannel, ask: PlanBoundary | None) -> dict[str, Any]:
    if host.plans is None or ask is None:
        raise PlanRequired("There is no open plan here, so there is nothing to stop.")
    with host.plans.closing(plan_id) as question:
        answer = ask(question)
        question.is_stopped = answer == "yes"
    progress = question.progress
    if question.is_stopped:
        auditor = plan_auditor_for(project, host.scope_id)
        write_plan_record(lambda: auditor.closed(progress), host.notes, _RECORD)
        return _progress_answer("closed", progress, what_next(progress))
    why = (
        "The user keeps the plan."
        if answer == "no"
        else "There is no valid answer, so the plan stays open; the note beside this answer says why."
    )
    return _progress_answer("declined", progress, f"{why} {what_next(progress)}")


def _items(plan: StatedPlan) -> list[dict[str, str]]:
    return [{"title": item.title, "state": "open"} for item in plan.items]


def _progress_answer(status: str, progress: PlanProgress, following: str) -> dict[str, Any]:
    items = [
        {"title": item.title, "state": state} for item, state in zip(progress.plan.items, progress.states, strict=True)
    ]
    return _answer(status, progress.plan_id, items, progress.next_item, following)


def _answer(
    status: str, plan_id: str | None, items: list[dict[str, str]], next_item: str | None, following: str
) -> dict[str, Any]:
    return {"status": status, "plan": plan_id, "items": items, "next_item": next_item, "next": following}
