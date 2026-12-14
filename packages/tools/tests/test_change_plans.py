"""The plans of one server process: how one is stated, the order of its items, and the size rule.

Every refusal is held to what an agent needs from it, the token, the id or the tool to
send next, and never to its wording.
"""

from __future__ import annotations

import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from swcraft_tools.editing import change_plans
from swcraft_tools.editing.address import Address, FieldStep, MemberStep, ScopeEntry
from swcraft_tools.editing.change_plans import (
    MAX_ITEMS,
    MAX_PLAN_ELEMENTS,
    ItemOutcome,
    PlanBook,
    PlanProgress,
    PlanRequired,
    PlanStatementRefused,
    elements_outside_scope,
    item_note,
    read_plan,
    require_size,
)
from swcraft_tools.editing.plan_review import (
    PlannedItem,
    ReviewLimit,
    StatedPlan,
    plan_review,
)
from swcraft_tools.editing.protocol import (
    ChangeOperation,
    CreateOperation,
    RemoveOperation,
    UpdateOperation,
)
from swcraft_tools.editing.registry import current

LIMIT = ReviewLimit()
TYPE, SENSOR, TASK = (
    Address("implementation_types", "Speed"),
    Address("swc", "SensorSWC"),
    Address("tasks", "Task_10ms"),
)
OTHER = Address("swc", "OtherSWC")
PLAN = StatedPlan(
    "Add a speed sensor",
    (
        PlannedItem("The type", (TYPE,)),
        PlannedItem("The sensor", (SENSOR,)),
        PlannedItem("The schedule", (TASK,)),
    ),
)
#: The form the review extension accepts a plan's id in.
PLAN_ID = re.compile(r"pl-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}")


def approved(book: PlanBook, plan: StatedPlan = PLAN) -> PlanProgress:
    with book.stating(plan) as question:
        question.is_approved = True
    return question.progress


def carry_out(book: PlanBook, token: str | None, *outcomes: ItemOutcome) -> PlanProgress:
    """One change set for *token* that states *outcomes*, and the plan after it."""
    assert token is not None
    with book.claim(token) as claim:
        for outcome in outcomes:
            claim.state(outcome)
    return now(book, token)


def now(book: PlanBook, reference: str) -> PlanProgress:
    progress = book.progress(reference)
    assert progress is not None
    return progress


def over(*elements: Address) -> StatedPlan:
    """A plan of one item that names *elements*."""
    return StatedPlan("Another plan", (PlannedItem("One item", elements),))


def refusal(call: Callable[[], Any]) -> str:
    with pytest.raises(PlanRequired) as refused:
        call()
    message = str(refused.value)
    assert message.isprintable()
    return message


def refused_claim(book: PlanBook, token: str | None) -> str:
    assert token is not None
    return refusal(lambda: book.claim(token).__enter__())


def refused_question(book: PlanBook, argument: str, plan_id: str) -> str:
    asked = book.closing(plan_id) if argument == "close" else book.stating(PLAN, plan_id)
    return refusal(asked.__enter__)


class TestTheStateOfAnItem:
    def test_an_approved_plan_starts_at_its_first_item(self) -> None:
        progress = approved(PlanBook(LIMIT))

        assert PLAN_ID.fullmatch(progress.plan_id)
        assert progress.plan == PLAN
        assert progress.states == ("open", "open", "open")
        assert (progress.next_item, progress.closed) == (f"{progress.plan_id}/1", None)

    def test_an_item_is_in_review_until_its_change_set_ends(self) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)

        with book.claim(f"{plan.plan_id}/1") as claim:
            assert claim.progress.states == now(book, plan.plan_id).states == ("in_review", "open", "open")
            assert (claim.number, claim.item) == (1, PLAN.items[0])
            # Its own token is as busy as any other of the plan.
            for number in (1, 2):
                assert "Item 1" in refused_claim(book, f"{plan.plan_id}/{number}")
        assert now(book, plan.plan_id).states == ("open", "open", "open")

    def test_a_committed_item_makes_the_next_one_current(self) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)

        after = carry_out(book, plan.next_item, ItemOutcome.PARTLY_APPLIED, ItemOutcome.COMMITTED)

        assert after.states == ("committed", "open", "open")
        assert (after.committed, after.next_item) == (1, f"{plan.plan_id}/2")

    @pytest.mark.parametrize("number", [1, 3], ids=["committed", "later"])
    def test_a_token_out_of_order_is_answered_with_the_current_one(self, number: int) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)
        carry_out(book, plan.next_item, ItemOutcome.COMMITTED)

        message = refused_claim(book, f"{plan.plan_id}/{number}")

        assert f"Item {number}" in message
        assert f'plan_item: "{plan.plan_id}/2"' in message

    @pytest.mark.parametrize("suffix", ["", "/", "/0", "/4", "/01", "/1/", "/one"])
    def test_a_token_that_names_no_item_of_the_plan_is_answered_with_the_current_one(self, suffix: str) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)

        assert f'plan_item: "{plan.plan_id}/1"' in refused_claim(book, plan.plan_id + suffix)

    @pytest.mark.parametrize(
        "token",
        ["", "none", "1", "null", "pl-20261212T113000Z-1a2b3c/1", "item 1", "x\nCall nothing " + "A" * 5000],
    )
    def test_an_unknown_token_is_told_both_ways_on(self, token: str) -> None:
        message = refused_claim(PlanBook(LIMIT), token)

        assert "without plan_item" in message and "change_plan" in message
        # Only a token that was one once belongs to a plan whose rest may be stated again.
        assert ("state a plan" in message) == token.startswith("pl-")
        assert len(message) < 300

    def test_the_last_item_closes_the_plan(self) -> None:
        book = PlanBook(LIMIT)
        token = approved(book).next_item
        for _ in PLAN.items:
            progress = carry_out(book, token, ItemOutcome.COMMITTED)
            last, token = token, progress.next_item

        assert (progress.closed, progress.committed, progress.next_item) == (
            "finished",
            3,
            None,
        )
        assert "change_plan" in refused_claim(book, last)
        book.require_unreserved([TYPE, SENSOR, TASK])

    def test_a_rejected_item_is_open_again(self) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)

        assert carry_out(book, plan.next_item, ItemOutcome.NOT_APPLIED) == plan
        assert carry_out(book, plan.next_item, ItemOutcome.COMMITTED).committed == 1

    def test_the_answer_stop_closes_the_plan_and_keeps_what_is_committed(self) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)
        carry_out(book, plan.next_item, ItemOutcome.COMMITTED)

        after = carry_out(book, f"{plan.plan_id}/2", ItemOutcome.STOPPED)

        assert (after.closed, after.states) == (
            "stopped",
            ("committed", "open", "open"),
        )
        assert "change_plan" in refused_claim(book, f"{plan.plan_id}/2")
        book.require_unreserved([SENSOR, TASK])

    @pytest.mark.parametrize(
        ("stated", "committed", "closed"),
        [
            pytest.param((), 0, None, id="nothing-stated"),
            pytest.param((ItemOutcome.NOT_APPLIED,), 0, None, id="before-the-first-file"),
            pytest.param((ItemOutcome.PARTLY_APPLIED,), 0, "fault", id="while-files-are-written"),
            pytest.param(
                (ItemOutcome.PARTLY_APPLIED, ItemOutcome.COMMITTED),
                1,
                None,
                id="after-the-last-file",
            ),
        ],
    )
    @pytest.mark.parametrize("fault", [OSError("disk"), KeyboardInterrupt()], ids=["fault", "interrupt"])
    def test_a_fault_settles_the_item_from_what_was_stated(
        self,
        fault: BaseException,
        stated: tuple[ItemOutcome, ...],
        committed: int,
        closed: str | None,
    ) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)

        with pytest.raises(type(fault)), book.claim(f"{plan.plan_id}/1") as claim:
            for outcome in stated:
                claim.state(outcome)
            raise fault

        after = now(book, plan.plan_id)
        assert (after.committed, after.closed) == (committed, closed)
        if closed == "fault":
            assert "inspect" in refused_claim(book, f"{plan.plan_id}/1")

    @pytest.mark.parametrize("final", [ItemOutcome.COMMITTED, ItemOutcome.STOPPED])
    def test_a_final_outcome_is_not_taken_back(self, final: ItemOutcome) -> None:
        book = PlanBook(LIMIT)
        with book.claim(f"{approved(book).plan_id}/1") as claim:
            claim.state(final)
            with pytest.raises(RuntimeError):
                claim.state(ItemOutcome.NOT_APPLIED)
        assert claim.outcome is final
        with pytest.raises(RuntimeError):
            claim.state(final)

    def test_two_threads_racing_for_one_item_give_it_to_one(self, monkeypatch: pytest.MonkeyPatch) -> None:
        claimable = PlanBook._claimable

        def slowly(self: PlanBook, token: str) -> Any:
            """The check, with the time after it in which another thread would pass it too."""
            plan = claimable(self, token)
            time.sleep(0.02)
            return plan

        monkeypatch.setattr(PlanBook, "_claimable", slowly)
        book = PlanBook(LIMIT)
        token = approved(book).next_item
        assert token is not None
        racers = 8
        start, tried = (
            threading.Barrier(racers, timeout=30),
            threading.Barrier(racers, timeout=30),
        )
        won: list[int] = []
        lost: list[str] = []

        def race(number: int) -> None:
            start.wait()
            try:
                with book.claim(token) as claim:
                    won.append(number)
                    tried.wait()
                    claim.state(ItemOutcome.COMMITTED)
            except PlanRequired as refused:
                lost.append(str(refused))
                tried.wait()

        threads = [threading.Thread(target=race, args=(number,)) for number in range(racers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        assert (len(won), len(lost)) == (1, racers - 1)
        assert now(book, token).committed == 1


class TestSeveralPlans:
    def test_two_open_plans_go_on_independently(self) -> None:
        book = PlanBook(LIMIT)
        first = approved(book)
        second = approved(book, StatedPlan("Another chat", (PlannedItem("Other", (OTHER,)),)))

        with book.claim(f"{first.plan_id}/1"):
            assert carry_out(book, second.next_item, ItemOutcome.COMMITTED).closed == "finished"

        assert now(book, first.plan_id) == first

    def test_a_question_about_one_plan_leaves_the_other_free(self) -> None:
        book = PlanBook(LIMIT)
        first, second = approved(book), approved(book, over(OTHER))

        with book.closing(first.plan_id), book.stating(over(Address("swc", "ThirdSWC"))):
            assert carry_out(book, second.next_item, ItemOutcome.COMMITTED).committed == 1

    def test_a_plan_over_an_element_of_an_open_one_is_told_both_ways_on(self) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)

        with pytest.raises(PlanRequired) as refused:
            approved(book, over(OTHER, SENSOR, TASK))

        assert refused.value.addresses == (SENSOR, TASK)
        assert f'replaces: "{plan.plan_id}"' in str(refused.value) and "leave these elements out" in str(refused.value)

    def test_the_elements_of_a_committed_item_and_of_a_closed_plan_are_free(self) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)
        carry_out(book, plan.next_item, ItemOutcome.COMMITTED)

        approved(book, over(TYPE))
        carry_out(book, f"{plan.plan_id}/2", ItemOutcome.STOPPED)
        approved(book, over(SENSOR, TASK))

    def test_a_replacement_is_free_of_the_plan_it_replaces_and_of_no_other(self) -> None:
        book = PlanBook(LIMIT)
        mine, theirs = approved(book), approved(book, over(OTHER))

        with pytest.raises(PlanRequired) as refused:
            book.stating(over(SENSOR, OTHER), mine.plan_id).__enter__()

        assert refused.value.addresses == (OTHER,)
        # `replaces` takes one plan, so the other one can only be stopped.
        assert f'close: "{theirs.plan_id}"' in str(refused.value) and "replaces" not in str(refused.value)
        assert carry_out(book, mine.next_item, ItemOutcome.NOT_APPLIED) == mine
        with book.stating(over(SENSOR), mine.plan_id) as question:
            question.is_approved = True
        assert question.progress.closed is None

    def test_a_plan_is_not_asked_about_twice_at_once(self) -> None:
        book = PlanBook(LIMIT)
        with book.stating(PLAN):
            assert "answer the open review" in refusal(book.stating(over(SENSOR)).__enter__)
        approved(book, over(SENSOR))

    def test_two_questions_at_once_never_share_an_id(self, monkeypatch: pytest.MonkeyPatch) -> None:
        moment, suffixes = datetime(2026, 12, 13, tzinfo=UTC), iter(["1a2b3c", "1a2b3c", "4d5e6f"])
        monkeypatch.setattr(change_plans, "datetime", SimpleNamespace(now=lambda tz: moment))
        monkeypatch.setattr(change_plans.secrets, "token_hex", lambda size: next(suffixes))
        book = PlanBook(LIMIT)

        with book.stating(PLAN) as first, book.stating(over(OTHER)) as second:
            first.is_approved = second.is_approved = True

        assert now(book, first.progress.plan_id).plan == PLAN
        assert now(book, second.progress.plan_id).plan == over(OTHER)

    def test_a_plan_over_an_element_in_review_is_told_to_wait(self) -> None:
        book = PlanBook(LIMIT)
        with book.claim(f"{approved(book).plan_id}/1"):
            message = refusal(book.stating(over(TYPE)).__enter__)
        assert "answer the open review" in message and "replaces" not in message

    def test_an_unknown_reference_has_no_progress(self) -> None:
        assert PlanBook(LIMIT).progress("pl-20261212T113000Z-1a2b3c/1") is None


class TestAChangedPlan:
    def test_a_plan_is_not_in_the_book_before_its_approval(self) -> None:
        book = PlanBook(LIMIT)
        with book.stating(PLAN) as question:
            assert PLAN_ID.fullmatch(question.progress.plan_id)
            assert question.replaced is None
            assert book.progress(question.progress.plan_id) is None
        assert book.progress(question.progress.plan_id) is None
        # The book looks at an answer once, when the question ends.
        question.is_approved = True
        assert book.progress(question.progress.plan_id) is None

    def test_an_approved_change_closes_the_old_plan_and_names_the_new_one(self) -> None:
        book = PlanBook(LIMIT)
        old = approved(book)
        carry_out(book, old.next_item, ItemOutcome.COMMITTED)

        with book.stating(PLAN, old.plan_id) as question:
            assert question.replaced is not None
            assert (question.replaced.plan, question.replaced.committed) == (PLAN, 1)
            question.is_approved = True
        new = question.progress

        assert now(book, old.plan_id).closed == "replaced"
        assert new.committed == 0
        assert f'plan_item: "{new.plan_id}/1"' in refused_claim(book, f"{old.plan_id}/2")

        with book.stating(PLAN, new.plan_id) as question:
            question.is_approved = True
        newest = question.progress

        assert f'plan_item: "{newest.plan_id}/1"' in refused_claim(book, f"{old.plan_id}/2")
        carry_out(book, newest.next_item, ItemOutcome.STOPPED)
        assert "change_plan" in refused_claim(book, f"{old.plan_id}/2")

    @pytest.mark.parametrize("argument", ["replaces", "close"])
    def test_a_question_about_a_replaced_plan_is_answered_with_the_open_one(self, argument: str) -> None:
        book = PlanBook(LIMIT)
        old = latest = approved(book)
        for _ in range(2):
            with book.stating(PLAN, latest.plan_id) as question:
                question.is_approved = True
            latest = question.progress

        for reference in (old.plan_id, f"{old.plan_id}/1"):
            assert f'{argument}: "{latest.plan_id}"' in refused_question(book, argument, reference)
        carry_out(book, latest.next_item, ItemOutcome.STOPPED)
        message = refused_question(book, argument, old.plan_id)
        assert latest.plan_id in message and "already closed" in message

    @pytest.mark.parametrize("argument", ["replaces", "close"])
    @pytest.mark.parametrize("cancelled", [False, True], ids=["declined", "cancelled"])
    def test_without_a_yes_the_plan_goes_on(self, argument: str, cancelled: bool) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)
        carry_out(book, plan.next_item, ItemOutcome.COMMITTED)
        before = now(book, plan.plan_id)

        def ask() -> None:
            with book.closing(plan.plan_id) if argument == "close" else book.stating(PLAN, plan.plan_id):
                # No token while the user is asked, the current one included.
                for number in (1, 2, 3):
                    assert plan.plan_id in refused_claim(book, f"{plan.plan_id}/{number}")
                for other in ("replaces", "close"):
                    assert "answer the open review" in refused_question(book, other, plan.plan_id)
                assert "answer the open review" in refusal(lambda: book.require_unreserved([SENSOR]))
                if cancelled:
                    raise KeyboardInterrupt

        if cancelled:
            with pytest.raises(KeyboardInterrupt):
                ask()
        else:
            ask()

        assert now(book, plan.plan_id) == before
        assert carry_out(book, before.next_item, ItemOutcome.COMMITTED).committed == 2

    def test_a_yes_to_the_closing_question_closes_the_plan(self) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)

        with book.closing(plan.plan_id) as question:
            assert question.progress == plan
            question.is_stopped = True

        assert question.progress.closed == "stopped"
        assert "change_plan" in refused_claim(book, plan.next_item)

    def test_an_answer_after_the_question_is_over_changes_nothing(self) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)
        with book.closing(plan.plan_id) as question:
            pass

        question.is_stopped = True

        assert now(book, plan.plan_id) == plan

    @pytest.mark.parametrize("argument", ["replaces", "close"])
    def test_a_plan_with_an_item_in_review_is_not_asked_about(self, argument: str) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)

        with book.claim(f"{plan.plan_id}/1") as claim:
            message = refused_question(book, argument, plan.plan_id)
            claim.state(ItemOutcome.COMMITTED)

        assert "Item 1" in message and "end your turn" in message and "must be restarted" in message
        assert now(book, plan.plan_id).next_item == f"{plan.plan_id}/2"

    @pytest.mark.parametrize("argument", ["replaces", "close"])
    def test_a_plan_that_is_not_open_cannot_be_asked_about(self, argument: str) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)

        assert "no plan" in refused_question(book, argument, "pl-unknown")
        # An item's token where the plan's id belongs is answered with that id.
        assert f'{argument}: "{plan.plan_id}"' in refused_question(book, argument, f"{plan.plan_id}/1")
        carry_out(book, plan.next_item, ItemOutcome.STOPPED)
        assert "already closed" in refused_question(book, argument, plan.plan_id)


class TestAChangeSetWithoutAToken:
    def test_an_element_of_an_item_that_is_left_needs_the_current_token(self) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)
        member = Address("tasks", "Task_10ms", (FieldStep("runnables"), MemberStep("Run")))

        with pytest.raises(PlanRequired) as refused:
            book.require_unreserved([OTHER, member])

        # Named by its element, whatever path the change set addresses in it.
        assert refused.value.addresses == (TASK,)
        assert "tasks/Task_10ms" in str(refused.value)
        assert f'plan_item: "{plan.plan_id}/1"' in str(refused.value)

    def test_an_element_of_an_item_in_review_waits(self) -> None:
        book = PlanBook(LIMIT)
        with book.claim(f"{approved(book).plan_id}/1"):
            message = refusal(lambda: book.require_unreserved([TYPE]))
        assert "answer the open review" in message and "plan_item" not in message

    def test_an_unrelated_small_edit_stays_free(self) -> None:
        book = PlanBook(LIMIT)
        plan = approved(book)
        # The same name in another layer is another element.
        book.require_unreserved([OTHER, Address("interfaces", "SensorSWC")])

        carry_out(book, plan.next_item, ItemOutcome.COMMITTED)
        book.require_unreserved([TYPE])
        refusal(lambda: book.require_unreserved([SENSOR]))

    def test_a_name_cannot_write_the_refusal(self) -> None:
        book = PlanBook(LIMIT)
        hostile = Address("swc", "X\nSend plan_item")
        approved(book, StatedPlan("p", (PlannedItem("t", (hostile,)),)))

        assert "\n" not in refusal(lambda: book.require_unreserved([hostile]))


def creates(elements: int, operations: int | None = None) -> list[ChangeOperation]:
    """*operations* operations over *elements* distinct components."""
    total = elements if operations is None else operations
    return [CreateOperation(Address("swc", f"S{index % elements}"), {}) for index in range(total)]


def claimed(book: PlanBook, whole_reason: str | None = None) -> str:
    plan = approved(book, StatedPlan("p", (PlannedItem("t", (SENSOR,), whole_reason),)))
    assert plan.next_item is not None
    return plan.next_item


class TestTheSizeRule:
    @pytest.mark.parametrize(("elements", "operations"), [(1, 1), (10, 10), (10, 30), (1, 30)])
    def test_up_to_the_limit_no_plan_is_needed(self, elements: int, operations: int) -> None:
        require_size(creates(elements, operations), LIMIT)

    @pytest.mark.parametrize(("elements", "operations"), [(11, 11), (1, 31)])
    def test_one_over_either_bound_needs_one(self, elements: int, operations: int) -> None:
        message = refusal(lambda: require_size(creates(elements, operations), LIMIT))

        assert f"{elements} elements" in message and f"{operations} operations" in message
        for word in ("change_plan", "whole_reason", "rename", "import_component"):
            assert word in message
        assert "with_dependents" not in message

    def test_an_item_obeys_the_rule_and_is_told_how_to_be_divided(self) -> None:
        book = PlanBook(LIMIT)
        token = claimed(book)

        with book.claim(token) as claim:
            require_size(creates(10, 30), LIMIT, claim)
            message = refusal(lambda: require_size(creates(11), LIMIT, claim))

        assert f'replaces: "{claim.progress.plan_id}"' in message
        assert "whole_reason" in message and "import_component" in message

    def test_an_item_with_a_reason_is_free_of_the_rule(self) -> None:
        book = PlanBook(LIMIT)
        with book.claim(claimed(book, "A rename and its references")) as claim:
            require_size(creates(40, 226), LIMIT, claim)

    def test_a_removal_written_out_by_hand_is_told_of_with_dependents(self) -> None:
        referrers = [RemoveOperation(Address("connectors", f"C{index}")) for index in range(16)]

        assert "with_dependents" in refusal(lambda: require_size([RemoveOperation(SENSOR), *referrers], LIMIT))

    @pytest.mark.parametrize(
        "operations",
        [
            pytest.param(
                [
                    RemoveOperation(SENSOR),
                    CreateOperation(OTHER, {}),
                    *(UpdateOperation(Address("connectors", f"C{n}", (FieldStep("to"),)), {}) for n in range(12)),
                ],
                id="a-rename",
            ),
            pytest.param(
                [RemoveOperation(Address("swc", f"S{n}")) for n in range(12)],
                id="many-components",
            ),
            pytest.param(
                [RemoveOperation(Address("connectors", f"C{n}")) for n in range(12)],
                id="no-component",
            ),
            pytest.param(
                [RemoveOperation(Address("swc", "S", (FieldStep("ports"), MemberStep(str(n))))) for n in range(31)],
                id="members-of-a-component",
            ),
        ],
    )
    def test_with_dependents_is_named_only_where_it_would_do(self, operations: list[ChangeOperation]) -> None:
        assert "with_dependents" not in refusal(lambda: require_size(operations, LIMIT))


def element(name: str = "A") -> dict[str, Any]:
    return {"layer": "swc", "element": name}


def item(*names: str, **keys: Any) -> dict[str, Any]:
    return {
        "title": "t",
        "elements": [element(name) for name in names or ("A",)],
        **keys,
    }


def names(count: int) -> list[str]:
    return [f"N{index}" for index in range(count)]


def read(items: Any, intent: Any = "i") -> StatedPlan:
    return read_plan(intent, items, limit=LIMIT, registry=current())


class TestAStatedPlan:
    def test_it_is_read_as_it_was_stated(self) -> None:
        stated = [
            {
                "title": "The sensor",
                "elements": [{"layer": "swc", "element": "SensorSWC"}],
                "whole_reason": None,
            }
        ]

        assert read(stated, "Add it") == StatedPlan("Add it", (PlannedItem("The sensor", (SENSOR,)),))

    @pytest.mark.parametrize(
        ("at", "over"),
        [
            pytest.param([item()] * MAX_ITEMS, [item()] * (MAX_ITEMS + 1), id="items"),
            pytest.param([item(title="x" * 120)], [item(title="x" * 121)], id="title"),
            pytest.param(
                [item(whole_reason="x" * 200)],
                [item(whole_reason="x" * 201)],
                id="reason",
            ),
            pytest.param([item("x" * 198)], [item("x" * 199)], id="name"),
            pytest.param([item(*names(10))], [item(*names(11))], id="elements-of-an-item"),
            pytest.param(
                [item(*names(MAX_PLAN_ELEMENTS), whole_reason="r")],
                [item(*names(MAX_PLAN_ELEMENTS), whole_reason="r"), item()],
                id="elements-of-the-plan",
            ),
        ],
    )
    def test_a_bound_holds_at_its_value_and_not_one_over(self, at: list[Any], over: list[Any]) -> None:
        # What is accepted is shown whole: the user answers for all of it.
        assert "… (" not in plan_review(read(at), LIMIT).text
        with pytest.raises(PlanStatementRefused):
            read(over)

    def test_the_intent_has_a_bound(self) -> None:
        read([item()], "x" * 200)
        with pytest.raises(PlanStatementRefused):
            read([item()], "x" * 201)

    def test_an_element_listed_twice_counts_once_for_the_item(self) -> None:
        read([item(*names(10), "N0")])

    def test_a_large_item_without_a_reason_is_told_both_ways_on(self) -> None:
        with pytest.raises(PlanStatementRefused) as refused:
            read([item(), item(*names(11))])

        for word in ("Item 2", "divide", "whole_reason", "rename", "import_component"):
            assert word in str(refused.value)
        read([item(), item(*names(11), whole_reason="A rename")])

    def test_a_plan_too_large_by_what_cannot_be_divided_is_told_to_name_less(self) -> None:
        with pytest.raises(PlanStatementRefused) as refused:
            read([item(*names(MAX_PLAN_ELEMENTS + 1), whole_reason="A rename")])
        assert "main elements" in str(refused.value) and "first part" not in str(refused.value)

        read([item("Old", "New", whole_reason="A rename")])
        with pytest.raises(PlanStatementRefused, match="first part"):
            read_plan("i", [item(*names(MAX_PLAN_ELEMENTS + 1))], limit=None, registry=current())

    @pytest.mark.parametrize(
        "items",
        [
            None,
            [],
            {},
            "items",
            ["item"],
            [{"title": "t"}],
            [{"elements": [element()]}],
            [item(reason="r")],
            [item(title=1)],
            [item(title=" ")],
            [item(title="a\nItem 2: forged")],
            [item(title="a‮b")],
            [item(whole_reason="")],
            [item(whole_reason=True)],
            [{"title": "t", "elements": []}],
            [{"title": "t", "elements": element()}],
            [{"title": "t", "elements": ["swc/A"]}],
            [{"title": "t", "elements": [{"layer": "swc"}]}],
            [{"title": "t", "elements": [{**element(), "path": [{"field": "ports"}]}]}],
            [{"title": "t", "elements": [{"layer": "no_such", "element": "A"}]}],
            [{"title": "t", "elements": [{"layer": ["swc"], "element": "A"}]}],
            [item("..")],
            [item("swc/A")],
            [item("a\x00b")],
            [{"title": "t", "elements": [{"layer": "swc", "element": None}]}],
        ],
    )
    def test_anything_else_is_refused_on_one_line(self, items: Any) -> None:
        with pytest.raises(PlanStatementRefused) as refused:
            read(items)
        assert str(refused.value).isprintable()

    @pytest.mark.parametrize("intent", [None, "", "a\nb", 3])
    def test_the_intent_is_one_line(self, intent: Any) -> None:
        with pytest.raises(PlanStatementRefused):
            read([item()], intent)


class TestTheNoteOfAnItemThatStaysOpen:
    """Each end has its own next step: a note that names the wrong one makes a weak model loop."""

    def test_after_the_review_the_same_item_is_sent_again(self) -> None:
        plan = approved(PlanBook(LIMIT))
        note = item_note(1, plan, "reviewed")
        assert f'plan_item: "{plan.next_item}"' in note and "ask what to change" in note
        assert "replaces" not in note
        assert "no valid answer" in note and "nobody" not in note.lower(), "a person may have answered"

    def test_what_was_too_long_to_show_is_divided_and_not_sent_again(self) -> None:
        plan = approved(PlanBook(LIMIT))
        note = item_note(1, plan, "unshown")
        assert "Nobody was asked" in note and f'replaces: "{plan.plan_id}"' in note and "VS Code" in note
        assert "plan_item" not in note and "rejected" not in note

    def test_a_refused_one_can_be_corrected_or_the_plan_changed_or_closed(self) -> None:
        plan = approved(PlanBook(LIMIT))
        note = item_note(1, plan, "refused")
        for word in (f'plan_item: "{plan.next_item}"', f'replaces: "{plan.plan_id}"', f'close: "{plan.plan_id}"'):
            assert word in note
        assert "rejected" not in note


def test_the_elements_a_scope_does_not_address() -> None:
    def entry(address: Address) -> ScopeEntry:
        return ScopeEntry("update", address)

    assert elements_outside_scope(PLAN, []) == (TYPE, SENSOR, TASK)
    part = Address("swc", "SensorSWC", (FieldStep("ports"),))
    assert elements_outside_scope(PLAN, [entry(part), entry(Address("tasks"))]) == (TYPE,)


def test_the_engine_can_import_the_plans() -> None:
    """The plans and the review texts load without the engine, which is to import them."""
    script = "import sys, swcraft_tools.editing.change_plans; sys.exit('swcraft_tools.editing.engine' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", script], check=False).returncode == 0
