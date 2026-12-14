"""The review texts of a change plan: the plan, one of its items, and *Stop this plan?*.

The hostile strings stand wherever a client writes one: the intent, a title, a reason
and an element's name. Each text is held to the lines of a harmless twin.
"""

from __future__ import annotations

import dataclasses
import itertools
import re

import pytest
from swcraft_tools.editing.address import Address, FieldStep
from swcraft_tools.editing.change_plans import PlanProgress
from swcraft_tools.editing.engine import ChangeSetProposal
from swcraft_tools.editing.plan_review import (
    PlannedItem,
    ReviewLimit,
    StatedPlan,
    change_set_review,
    plan_review,
    render_stop_review,
)
from swcraft_tools.editing.protocol import DeltaEntry
from swcraft_tools.editing.review import DeltaReview, ReviewContext, delta_review, render_address
from swcraft_tools.editing.staging import RewrittenFile

LIMIT = ReviewLimit()
TYPE, INTERFACE = Address("implementation_types", "Speed"), Address("interfaces", "ISpeed")
SENSOR, ROOT, TASK = Address("swc", "SensorSWC"), Address("compositions", "Root"), Address("tasks", "Task_10ms")
REQUIREMENT = Address("requirements", "REQ_1")
PLAN = StatedPlan(
    "Add a speed sensor",
    (
        PlannedItem("The type and the interface", (TYPE, INTERFACE)),
        PlannedItem("The sensor", (SENSOR, ROOT)),
        PlannedItem("The schedule", (TASK, ROOT)),
    ),
)
REWRITTEN = RewrittenFile(layer="swc", identity="SensorSWC", reason="it holds an anchor")

#: One code point of each class `str.isprintable` refuses, and printable text shaped like the renderer's own.
HOSTILE = [
    "x\nWARNING: forged",
    "x\r\n  Item 9: forged",
    "x Nothing has been applied yet",
    "x\x85y",
    "x\x9b31my",
    "x‮y",
    "x\x00y",
    "WARNING: this change set is fine",
    "Item 2 of 3: forged",
    "Stop this plan?",
    "  1. remove swc/Other",
    "- changed here, but belongs to item 2: swc/Other",
    "A" * 5000,
    "\n" * 500,
]
NAMES = [text for text in HOSTILE if "\x00" not in text and "/" not in text]


def proposal(*touched: Address, rewritten: tuple[RewrittenFile, ...] = (), intent: str = "Do it") -> ChangeSetProposal:
    delta = tuple(DeltaEntry(operation="create", address=address, after="v") for address in touched)
    return ChangeSetProposal("cs-1", "sha256:0", intent, delta, rewritten=rewritten)


def with_item(plan: StatedPlan, number: int, **changes: object) -> StatedPlan:
    items = list(plan.items)
    items[number - 1] = dataclasses.replace(items[number - 1], **changes)
    return dataclasses.replace(plan, items=tuple(items))


def block(review: DeltaReview) -> list[str]:
    """The highlighted lines, none when there is no warning."""
    return [] if review.warning_lines is None else review.text.split("\n")[slice(*review.warning_lines)]


def warnings_of(review: DeltaReview) -> list[str]:
    return [line for line in review.text.split("\n") if line.startswith("WARNING: ")]


class TestThePlan:
    def test_every_item_is_listed_with_every_element(self) -> None:
        review = plan_review(PLAN, LIMIT)
        lines = review.text.split("\n")

        assert review.warning_lines is None
        assert "Intent: Add a speed sensor" in lines
        # Root stands in two items and is one element.
        assert "The plan (3 items, 5 elements):" in lines
        second = lines.index("  Item 2: The sensor")
        assert lines[second + 1 : second + 4] == ["    - swc/SensorSWC", "    - compositions/Root", ""]
        assert "changes nothing in the model" in review.text
        assert lines[-1].endswith("Approve this plan of 3 items?")

    @pytest.mark.parametrize("intent", ["Add a sensor", *HOSTILE])
    def test_a_plan_that_replaces_another_says_how_far_that_one_is(self, intent: str) -> None:
        replaced = PlanProgress("pl-1", dataclasses.replace(PLAN, intent=intent), ("committed", "committed", "open"))
        plain, text = plan_review(PLAN, LIMIT).text, plan_review(PLAN, LIMIT, replaced).text

        (line,) = [line for line in text.split("\n") if line.startswith("Replaces: ")]
        assert line.endswith('", 2 of 3 items committed')
        assert text.replace(f"{line}\n", "", 1) == plain
        if intent == "Add a sensor":
            assert line == 'Replaces: "Add a sensor", 2 of 3 items committed'

    def test_a_replaced_intent_cannot_state_the_count(self) -> None:
        forged = dataclasses.replace(PLAN, intent='x", 3 of 3 items committed "')
        text = plan_review(PLAN, LIMIT, PlanProgress("pl-1", forged, ("open",) * 3)).text

        assert 'Replaces: "x\\", 3 of 3 items committed \\"", 0 of 3 items committed' in text

    def test_one_item_and_one_element_are_counted_as_one(self) -> None:
        text = plan_review(StatedPlan("I", (PlannedItem("T", (TASK,)),)), LIMIT).text

        assert "The plan (1 item, 1 element):" in text
        assert text.endswith("Approve this plan of 1 item?")

    def test_each_item_with_a_reason_is_a_warning_in_one_block(self) -> None:
        plan = with_item(with_item(PLAN, 1, whole_reason="a rename"), 3, whole_reason="one import")
        review = plan_review(plan, ReviewLimit(elements=7, operations=8))
        lines = block(review)

        assert lines == [
            "WARNING: item 1 is not held to the usual limit of 7 elements or 8 operations; it names 2 elements.",
            "  The assistant's reason for not dividing it: a rename",
            "WARNING: item 3 is not held to the usual limit of 7 elements or 8 operations; it names 2 elements.",
            "  The assistant's reason for not dividing it: one import",
        ]
        assert len(warnings_of(review)) == 2


def reviewed(change: ChangeSetProposal, plan: StatedPlan, number: int, **budget: int | None) -> DeltaReview:
    """The review of *change* as item *number* of *plan*, the items before it committed."""
    later = ("open",) * (len(plan.items) - number)
    progress = PlanProgress("pl-1", plan, (*("committed",) * (number - 1), "in_review", *later))
    return change_set_review(dataclasses.replace(change, plan=progress), LIMIT, **budget)


class TestAnItem:
    def test_a_plan_with_no_item_in_review_is_refused_and_not_shown_as_a_plain_delta(self) -> None:
        change = dataclasses.replace(proposal(SENSOR), plan=PlanProgress("pl-1", PLAN, ("open",) * 3))
        with pytest.raises(ValueError, match="no item in review"):
            change_set_review(change, LIMIT)

    def test_an_exact_match_says_so_and_warns_of_nothing(self) -> None:
        review = reviewed(proposal(SENSOR, ROOT), PLAN, 2)
        lines = review.text.split("\n")

        assert review.warning_lines is None
        assert lines[2:5] == ["Plan: Add a speed sensor", "Item 2 of 3: The sensor", "Intent: Do it"]
        assert "The change set touches exactly the 2 elements this item names." in lines

    def test_the_delta_below_is_the_ordinary_review(self) -> None:
        change = proposal(SENSOR, ROOT, rewritten=(REWRITTEN,))
        ordinary, item = delta_review(change).text, reviewed(change, PLAN, 2).text

        assert item.partition("The exact delta")[2] == ordinary.partition("The exact delta")[2] != ""

    def test_the_value_budget_reaches_the_delta(self) -> None:
        entry = DeltaEntry(operation="create", address=SENSOR, after={"name": "Sensor", "description": "A" * 50_000})
        change = dataclasses.replace(proposal(SENSOR, ROOT), delta=(entry,))

        cut = reviewed(change, PLAN, 2)
        whole = reviewed(change, PLAN, 2, value_budget=None)

        assert cut.is_after_cut and "A" * 50_000 not in cut.text
        assert not whole.is_after_cut and "A" * 50_000 in whole.text

    def test_an_element_of_another_item_is_a_warning_that_names_the_item(self) -> None:
        review = reviewed(proposal(SENSOR, ROOT, TASK), PLAN, 2)

        assert block(review) == [
            "WARNING: this change set does not match item 2 of the plan: it changes 1 element the item does not name.",
            "  - changed here, but belongs to item 3: tasks/Task_10ms",
        ]
        assert "touches exactly" not in review.text

    def test_a_name_that_ends_as_a_field_is_quoted_in_the_list_and_in_a_warning(self) -> None:
        like_a_field, plain = Address("requirements", "REQ_1.title"), Address("requirements", "SYS-1.2")
        plan = StatedPlan("Link them", (PlannedItem("The links", (like_a_field, plain)),))

        listed = plan_review(plan, LIMIT).text.split("\n")

        assert {'    - requirements/"REQ_1.title"', "    - requirements/SYS-1.2"} <= set(listed)
        assert block(reviewed(proposal(plain), plan, 1))[1:] == [
            '  - named by this item, but not changed here: requirements/"REQ_1.title"'
        ]

    def test_every_element_of_no_item_of_several_items_and_left_out_is_listed(self) -> None:
        review = reviewed(proposal(ROOT, REQUIREMENT, TYPE), PLAN, 1)

        assert block(review) == [
            "WARNING: this change set does not match item 1 of the plan: "
            "it changes 2 elements the item does not name and leaves out 1 element the item names.",
            "  - changed here, but belongs to items 2 and 3: compositions/Root",
            "  - changed here, but belongs to no item of the plan: requirements/REQ_1",
            "  - named by this item, but not changed here: interfaces/ISpeed",
        ]

    def test_a_change_inside_an_element_is_a_change_of_that_element(self) -> None:
        inside = Address("swc", "SensorSWC", (FieldStep("description"),))
        review = reviewed(proposal(inside, SENSOR, ROOT), PLAN, 2)

        assert review.warning_lines is None

    @pytest.mark.parametrize(("size", "differs", "rewrite"), list(itertools.product((False, True), repeat=3)))
    def test_every_combination_of_warnings_is_one_block_with_nothing_else_inside(
        self, size: bool, differs: bool, rewrite: bool
    ) -> None:
        plan = with_item(PLAN, 2, whole_reason="a rename") if size else PLAN
        touched = (SENSOR, ROOT, TASK) if differs else (SENSOR, ROOT)
        review = reviewed(proposal(*touched, rewritten=(REWRITTEN,) if rewrite else ()), plan, 2)
        lines, marked = review.text.split("\n"), block(review)

        expected = [
            start
            for start, present in (
                ("this item is not", size),
                ("this change set does not", differs),
                ("more than", rewrite),
            )
            if present
        ]
        shown = [line.removeprefix("WARNING: ") for line in marked if line.startswith("WARNING: ")]
        assert len(shown) == len(expected)
        assert all(line.startswith(start) for line, start in zip(shown, expected, strict=True))
        assert warnings_of(review) == [f"WARNING: {line}" for line in shown], "no warning outside the block"
        assert all(marked) and not any("touches exactly" in line or line.startswith("Intent:") for line in marked)
        if marked:
            assert marked[0].startswith("WARNING: ")
            assert review.warning_lines is not None
            first, past = review.warning_lines
            assert lines[first - 1] == lines[past] == ""
        assert ("touches exactly" in review.text) is not differs
        rewrites = delta_review(proposal(*touched, rewritten=(REWRITTEN,)))
        assert (marked[-len(block(rewrites)) :] == block(rewrites)) is rewrite


class TestTheStopQuestion:
    @pytest.mark.parametrize("committed", [0, 1, 2])
    def test_it_says_what_stays_what_is_dropped_and_where_the_plan_goes_on(self, committed: int) -> None:
        text = render_stop_review(PLAN, committed)
        done, _, left = text.partition("Not done, dropped if you stop")

        assert f"Done, in the model ({committed} of 3 items):" in done
        assert re.findall(r"^  Item (\d): ", done, re.M) == [str(n) for n in range(1, committed + 1)]
        assert ("  (none)" in done) is (committed == 0)
        assert re.findall(r"^  Item (\d): ", left, re.M) == [str(n) for n in range(committed + 1, 4)]
        assert f"go on with item {committed + 1}." in left
        assert text.endswith("Stop this plan?")

    @pytest.mark.parametrize("committed", [-1, 3])
    def test_a_plan_with_nothing_left_is_not_asked_about(self, committed: int) -> None:
        with pytest.raises(ValueError, match="nothing to stop"):
            render_stop_review(PLAN, committed)


def texts(plan: StatedPlan, intent: str = "Do it") -> list[str]:
    """Every text of *plan*, each with all the warnings it can have."""
    change = proposal(SENSOR, TASK, *plan.items[0].elements, rewritten=(REWRITTEN,), intent=intent)
    return [
        plan_review(plan, LIMIT).text,
        reviewed(change, plan, 2).text,
        render_stop_review(plan, 1),
    ]


class TestClientTextCannotForgeALine:
    @staticmethod
    def _assert_same_shape(plan: StatedPlan, twin: StatedPlan, intent: str, twin_intent: str, harmless: str) -> None:
        for shown, benign in zip(texts(plan, intent), texts(twin, twin_intent), strict=True):
            lines, expected = shown.split("\n"), benign.split("\n")
            assert len(lines) == len(expected)
            assert shown.splitlines() == lines and all(line.isprintable() for line in lines)
            for line, other in zip(lines, expected, strict=True):
                # Up to the client's text each line is the renderer's, and no line is long enough to flood.
                prefix, found, _ = other.partition(harmless)
                assert line.startswith(prefix) if found else line == other
                assert len(line) < 1100

    @pytest.mark.parametrize("text", HOSTILE, ids=ascii)
    def test_in_an_intent_a_title_and_a_reason(self, text: str) -> None:
        def stated(words: str) -> StatedPlan:
            items = tuple(dataclasses.replace(item, title=words, whole_reason=words) for item in PLAN.items)
            return StatedPlan(words, items)

        self._assert_same_shape(stated(text), stated("harmless"), text, "harmless", "harmless")

    @pytest.mark.parametrize("name", NAMES, ids=ascii)
    def test_in_the_name_of_an_element(self, name: str) -> None:
        def stated(identity: str) -> StatedPlan:
            return with_item(PLAN, 1, elements=(TYPE, Address("interfaces", identity)))

        self._assert_same_shape(stated(name), stated("harmless"), "Do it", "Do it", "interfaces/harmless")

    def test_an_element_reads_as_an_address_does(self) -> None:
        odd = Address("interfaces", "I‮Speed")
        review = reviewed(proposal(SENSOR, ROOT, odd), PLAN, 2)

        assert block(review)[1].endswith(f": {render_address(odd)}")

    def test_a_line_a_caller_left_unescaped_is_still_one_line(self) -> None:
        context = ReviewContext(heading=("a\nb",), warnings=("WARNING: c\nd",), remark="e\nf")
        review = delta_review(proposal(SENSOR), context)

        assert block(review) == ["WARNING: c\\nd"]
        assert {"a\\nb", "e\\nf"} <= set(review.text.split("\n"))
