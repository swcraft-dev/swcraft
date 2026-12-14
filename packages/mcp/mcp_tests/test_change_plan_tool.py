"""``change_plan`` and ``change_set``'s ``plan_item`` over the wire: a plan is stated, carried out, changed, stopped.

Every call goes through the in-memory client, on the review channel the server asks on. The rules themselves are
``test_change_plans.py``'s and ``test_change_plan_engine.py``'s; here is what a client is answered, what the person is
asked and what the audit trail says.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import swcraft_mcp.server as server
import swcraft_tools.editing.engine as engine_mod
from fastmcp import Client
from fastmcp.exceptions import ToolError
from protocol_client import DECLINE, ScriptedHuman, ToolCallResult, audit_records, call, call_reviewed, list_tools
from scripted_panel import GARBAGE, SILENT, Panel, install_the_extension, pending_files
from swcraft_mcp import panel_review
from swcraft_tools.editing.change_plans import PlanBook
from swcraft_tools.editing.plan_review import ReviewLimit

from mcp_tests.test_approved_scope_channel import set_scope
from mcp_tests.test_review_mode import PLAIN, record_tool_call_ids, set_mode, the_one_tool_call, use_project

INTENT = "Add four requirements"


def requirement(name: str) -> dict[str, Any]:
    return {
        "operation": "create",
        "address": {"layer": "requirements", "element": name},
        "value": {
            "id": name,
            "title": name,
            "description": f"The system shall do {name}.",
            "req_type": "req",
            "version": 1,
            "source": "architecture",
        },
    }


def creation(layer: str, name: str, **value: Any) -> dict[str, Any]:
    address = {"layer": layer, "element": name}
    return {"operation": "create", "address": address, "value": {"name": name, **value}}


def item(title: str, *names: str, **more: Any) -> dict[str, Any]:
    return {"title": title, "elements": [{"layer": "requirements", "element": name} for name in names], **more}


#: Three items; the first writes two files, so that a fault can fall between them.
ITEMS = [item("The base", "REQ_A", "REQ_B"), item("The middle", "REQ_C"), item("The top", "REQ_D")]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project served under `elicit`, by a server that keeps no plan yet."""
    root = use_project(PLAIN, tmp_path, monkeypatch)
    monkeypatch.setattr(server, "_PLANS", PlanBook(ReviewLimit()))
    set_mode(monkeypatch, server.REVIEW_ELICIT)
    return root


def state_plan(*answers: bool | str, **arguments: Any) -> dict[str, Any]:
    """The answer to a stated plan, the person's answers scripted."""
    stated = {"intent": INTENT, "items": ITEMS} | arguments
    return call_reviewed(ScriptedHuman(*answers), "change_plan", **stated).structured


def send(answer: bool | str | None, *names: str, token: str | None = None) -> ToolCallResult:
    """A change set creating the requirements *names*; ``None`` where the person must not be asked."""
    human = ScriptedHuman(*([] if answer is None else [answer]))
    arguments = {} if token is None else {"plan_item": token}
    result = call_reviewed(
        human,
        "change_set",
        baseline=call("discover").structured["baseline"],
        operations=[requirement(name) for name in names],
        **arguments,
    )
    assert len(human.questions) == (0 if answer is None else 1), human.questions
    return result


def has(project: Path, *names: str) -> list[bool]:
    return [(project / "model/requirements" / f"{name}.yaml").exists() for name in names]


def plan_records(project: Path) -> list[tuple[str, str]]:
    """The operation and the result of every plan record, in log order."""
    return [
        (record["operation"], record["result"])
        for record in audit_records(project)
        if record["operation"].startswith("change_plan_")
    ]


class TestAPlanIsCarriedOut:
    def test_three_items_with_a_rejection_and_a_redo(self, project: Path) -> None:
        human = ScriptedHuman(True)
        plan = call_reviewed(human, "change_plan", intent=INTENT, items=ITEMS).structured
        assert (plan["status"], plan["next_item"]) == ("approved", f"{plan['plan']}/1")
        assert plan["items"] == [{"title": entry["title"], "state": "open"} for entry in ITEMS]
        assert plan["next_item"] in plan["next"]
        (question,) = human.questions
        assert all(name in question for name in ("The base", "The middle", "The top", "REQ_D"))
        assert has(project, "REQ_A") == [False]

        first = send(True, "REQ_A", "REQ_B", token=plan["next_item"])
        assert first.structured["status"] == "committed"
        second = f"{plan['plan']}/2"
        assert len(first.texts) == 2 and second in first.texts[1]

        rejected = send(False, "REQ_C", token=second)
        assert rejected.structured["status"] == "abandoned"
        assert second in rejected.texts[1]
        assert has(project, "REQ_A", "REQ_B", "REQ_C") == [True, True, False]

        assert send(True, "REQ_C", token=second).structured["status"] == "committed"
        last = send(True, "REQ_D", token=f"{plan['plan']}/3")
        assert last.structured["status"] == "committed"
        assert "plan_item" not in last.texts[1]
        assert plan_records(project) == [("change_plan_approved", "approved"), ("change_plan_closed", "finished")]

    def test_a_token_out_of_order_and_a_missing_one_are_refused_with_the_current_one(self, project: Path) -> None:
        plan = state_plan(True)
        for refused in (send(None, "REQ_C", token=f"{plan['plan']}/2"), send(None, "REQ_C")):
            assert refused.structured["error"] == "plan-required"
            assert plan["next_item"] in refused.structured["message"]
        assert send(True, "REQ_OTHER").structured["status"] == "committed"

    def test_a_large_change_set_is_sent_to_change_plan(self, project: Path) -> None:
        refused = send(None, *(f"REQ_{number}" for number in range(11))).structured
        assert refused["error"] == "plan-required"
        assert "change_plan" in refused["message"]

    def test_an_empty_token_is_one_that_is_not_given(self, project: Path) -> None:
        assert send(True, "REQ_A", token="").structured["status"] == "committed"

    def test_an_invented_token_on_a_small_change_is_told_to_leave_it_out(self, project: Path) -> None:
        refused = send(None, "REQ_A", token="none").structured
        assert refused["error"] == "plan-required" and "without plan_item" in refused["message"]

    def test_two_plans_of_two_chats_go_on_side_by_side(self, project: Path) -> None:
        mine = state_plan(True)
        theirs = state_plan(True, intent="Another chat", items=[item("Theirs", "REQ_X"), item("More", "REQ_Y")])
        assert send(True, "REQ_X", token=theirs["next_item"]).structured["status"] == "committed"
        assert send(True, "REQ_A", "REQ_B", token=mine["next_item"]).structured["status"] == "committed"
        assert send(True, "REQ_Y", token=f"{theirs['plan']}/2").structured["status"] == "committed"
        assert send(True, "REQ_C", token=f"{mine['plan']}/2").structured["status"] == "committed"

    def test_a_declined_plan_leaves_nothing_but_its_record(self, project: Path) -> None:
        declined = state_plan(False)
        assert (declined["status"], declined["plan"], declined["next_item"]) == ("declined", None, None)
        assert plan_records(project) == [("change_plan_declined", "declined")]
        assert send(True, "REQ_A").structured["status"] == "committed"


class TestAPlanIsChangedOrStopped:
    def test_a_second_plan_over_the_same_elements_is_refused_and_nobody_is_asked(self, project: Path) -> None:
        old = state_plan(True)
        human = ScriptedHuman()
        refused = call_reviewed(human, "change_plan", intent="The rest", items=ITEMS[1:]).structured
        assert refused["error"] == "plan-required" and human.questions == []
        assert f'replaces: "{old["plan"]}"' in refused["message"]
        assert refused["addresses"] == [*ITEMS[1]["elements"], *ITEMS[2]["elements"]]
        assert plan_records(project) == [("change_plan_approved", "approved")]

    def test_the_question_whether_to_stop_counts_what_is_committed(self, project: Path) -> None:
        plan = state_plan(True)
        send(True, "REQ_A", "REQ_B", token=plan["next_item"])
        human = ScriptedHuman(False)
        call_reviewed(human, "change_plan", close=plan["plan"])
        done, _, left = human.questions[0].partition("Not done")
        assert "1 of 3 items" in done and "The base" in done
        assert "2 of 3 items" in left and "The base" not in left

    def test_an_approved_replacement_closes_the_plan_it_replaces(self, project: Path) -> None:
        old = state_plan(True)
        send(True, "REQ_A", "REQ_B", token=old["next_item"])
        human = ScriptedHuman(True)
        rest = [item("All the rest", "REQ_C", "REQ_D")]
        new = call_reviewed(human, "change_plan", intent="The rest", items=rest, replaces=old["plan"]).structured
        assert new["status"] == "approved"
        assert f'Replaces: "{INTENT}", 1 of 3 items committed' in human.questions[0].split("\n")
        refused = send(None, "REQ_C", token=f"{old['plan']}/2").structured
        assert new["next_item"] in refused["message"]
        assert plan_records(project)[1:] == [("change_plan_approved", "approved"), ("change_plan_closed", "replaced")]

    def test_a_declined_replacement_leaves_the_plan_open(self, project: Path) -> None:
        old = state_plan(True)
        declined = state_plan(False, replaces=old["plan"])
        assert declined["status"] == "declined" and old["plan"] in declined["next"]
        assert send(True, "REQ_A", "REQ_B", token=old["next_item"]).structured["status"] == "committed"

    @pytest.mark.parametrize(
        ("answer", "status", "next_number", "recorded"),
        [(True, "closed", None, ["stopped"]), (False, "declined", 1, []), (DECLINE, "declined", 1, [])],
    )
    def test_a_close_asks_the_user_and_only_a_yes_stops_the_plan(
        self, project: Path, answer: bool | str, status: str, next_number: int | None, recorded: list[str]
    ) -> None:
        plan = state_plan(True)
        human = ScriptedHuman(answer)
        closed = call_reviewed(human, "change_plan", close=plan["plan"]).structured
        next_item = None if next_number is None else f"{plan['plan']}/{next_number}"
        assert (closed["status"], closed["plan"], closed["next_item"]) == (status, plan["plan"], next_item)
        (question,) = human.questions
        assert question.endswith("Stop this plan?") and "approve" not in question.lower()
        assert [result for _, result in plan_records(project)][1:] == recorded

    def test_an_unknown_plan_is_neither_closed_nor_replaced(self, project: Path) -> None:
        for arguments in ({"close": "pl-1"}, {"intent": INTENT, "items": ITEMS, "replaces": "pl-1"}):
            assert call_reviewed(ScriptedHuman(), "change_plan", **arguments).structured["error"] == "plan-required"


class TestAPlanThatIsNotWellStated:
    @pytest.mark.parametrize(
        "arguments",
        [
            {},
            {"intent": INTENT},
            {"intent": INTENT, "items": ITEMS, "close": "pl-1"},
            {"close": "pl-1", "replaces": "pl-1"},
            {"intent": INTENT, "items": [item("Too many", *(f"REQ_{number}" for number in range(11)))]},
            {"intent": INTENT, "items": [item("An unknown key", "REQ_A", why="x")]},
        ],
        ids=["nothing", "no-items", "both-shapes", "close-and-replaces", "a-large-item", "an-unknown-key"],
    )
    def test_it_is_refused_and_nobody_is_asked(self, project: Path, arguments: dict[str, Any]) -> None:
        human = ScriptedHuman()
        refused = call_reviewed(human, "change_plan", **arguments).structured
        assert (refused["error"], refused["failure_class"]) == ("schema-violation", "invalid")
        assert human.questions == [] and audit_records(project) == []

    def test_an_empty_argument_is_one_that_is_not_given(self, project: Path) -> None:
        assert state_plan(True, replaces="", close="")["status"] == "approved"

    def test_a_scoped_run_refuses_a_plan_beyond_its_scope(self, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        scope = [{"operation": "create", "address": entry} for entry in ITEMS[0]["elements"]]
        set_scope(monkeypatch, scope)
        refused = state_plan()
        assert refused["error"] == "unauthorized-delta"
        assert refused["addresses"] == [*ITEMS[1]["elements"], *ITEMS[2]["elements"]]

        plan = state_plan(True, items=ITEMS[:1])
        assert send(True, "REQ_A", "REQ_B", token=plan["next_item"]).structured["status"] == "committed"


class TestNobodyIsAsked:
    def test_stage_only_keeps_no_plan_and_needs_none(self, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        set_mode(monkeypatch, server.REVIEW_STAGE_ONLY)
        large = [item("Eleven", *(f"REQ_{number}" for number in range(11)))]
        staged = call("change_plan", intent=INTENT, items=large).structured
        assert (staged["status"], staged["plan"], staged["next_item"]) == ("staged", None, None)
        names = [f"REQ_{number}" for number in range(11)]
        assert send(None, *names).structured["status"] == "staged"
        refused = send(None, "REQ_A", token="pl-20261213T100000Z-aaaaaa/1").structured
        assert refused["error"] == "plan-required" and "without plan_item" in refused["message"]
        assert call("change_plan", close="pl-1").structured["error"] == "plan-required"
        assert plan_records(project) == []

    def test_the_whole_change_is_staged_where_a_later_item_alone_is_refused(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Nothing staged is in the model, so the items of a staged plan go as one change set, whatever its size."""
        set_mode(monkeypatch, server.REVIEW_STAGE_ONLY)
        base = [creation("application_types", "Angle", kind="application_type")]
        element = {"name": "angle", "application_type": "Angle"}
        later = [
            creation("interfaces", f"IAngle{number}", kind="sender_receiver", data_elements=[element])
            for number in range(ReviewLimit().elements)
        ]
        stated = [
            {"title": title, "elements": [operation["address"] for operation in operations]}
            for title, operations in (("The type", base), ("The interfaces", later))
        ]
        assert call("change_plan", intent="Add the angle", items=stated).structured["status"] == "staged"

        def stage(operations: list[dict[str, Any]]) -> dict[str, Any]:
            return call(
                "change_set", baseline=call("discover").structured["baseline"], operations=operations
            ).structured

        assert stage(base)["status"] == "staged"
        assert stage(later)["error"] == "broken-reference"
        assert stage([*base, *later])["status"] == "staged"

    def test_a_client_that_cannot_be_asked_gets_the_reason_and_no_decline_is_recorded(self, project: Path) -> None:
        answer, texts = call("change_plan", intent=INTENT, items=ITEMS)
        assert (answer["status"], answer["plan"]) == ("declined", None)
        assert len(texts) == 2 and "plan" in texts[1] and "change set" not in texts[1]
        assert plan_records(project) == []


#: What a text about a question without a valid answer says, and what it may not: someone may have answered.
NO_VALID_ANSWER = re.compile(r"\bno valid answer\b", re.I)
NOBODY = re.compile(r"\b(?:nobody|no one|no human)\b", re.I)


class TestThePanel:
    @pytest.fixture(autouse=True)
    def _panel_mode(self, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        set_mode(monkeypatch, server.REVIEW_PANEL)

    def test_a_plan_an_item_a_stop_and_a_plan_stop(self, project: Path) -> None:
        install_the_extension()
        panel = Panel("approve", "approve", "stop", "approve", "stop")
        with panel.running():
            plan = call("change_plan", intent=INTENT, items=ITEMS).structured
            first = call(
                "change_set",
                baseline=call("discover").structured["baseline"],
                operations=[requirement("REQ_A"), requirement("REQ_B")],
                plan_item=plan["next_item"],
            )
            second = call(
                "change_set",
                baseline=first.structured["baseline"],
                operations=[requirement("REQ_C")],
                plan_item=f"{plan['plan']}/2",
            )
            another = call("change_plan", intent=INTENT, items=ITEMS[1:]).structured
            closed = call("change_plan", close=another["plan"]).structured

        assert [first.structured["status"], second.structured["status"]] == ["committed", "abandoned"]
        assert "stopped" in second.texts[1]
        assert closed["status"] == "closed"
        assert panel.kinds == ["plan", "delta", "delta", "plan", "plan-stop"]
        stated, _, _, _, stop = panel.records
        assert (stated["change_set_id"], stated["baseline"]) == (plan["plan"], None)
        assert {entry["state"] for entry in stated["plan"]["items"]} == {"open"}
        assert stop["change_set_id"] == another["plan"]
        assert {entry["state"] for entry in stop["plan"]["items"]} == {"open"}
        assert has(project, "REQ_A", "REQ_B", "REQ_C") == [True, True, False]
        assert [result for _, result in plan_records(project)] == ["approved", "stopped", "approved", "stopped"]

    def test_the_reason_for_a_large_item_is_marked_as_a_warning(self, project: Path) -> None:
        install_the_extension()
        names = [f"REQ_{number}" for number in range(11)]
        panel = Panel("approve")
        with panel.running():
            call("change_plan", intent=INTENT, items=[item("Large", *names, whole_reason="One rename")])
        (record,) = panel.records
        start, end = record["warning_lines"]
        marked = record["text"].split("\n")[start:end]
        assert marked[0].startswith("WARNING: item 1") and "One rename" in marked[-1]

    def test_the_stop_question_stands_at_the_first_item_that_is_left(self, project: Path) -> None:
        install_the_extension()
        panel = Panel("approve", "approve", "reject")
        with panel.running():
            plan = call("change_plan", intent=INTENT, items=ITEMS).structured
            call(
                "change_set",
                baseline=call("discover").structured["baseline"],
                operations=[requirement("REQ_A"), requirement("REQ_B")],
                plan_item=plan["next_item"],
            )
            call("change_plan", close=plan["plan"])
        stop = panel.records[-1]
        assert [entry["state"] for entry in stop["plan"]["items"]] == ["committed", "open", "open"]

    @pytest.mark.parametrize(
        ("answer", "note"),
        [
            pytest.param(GARBAGE, panel_review.mismatch_note, id="an-answer-that-does-not-match"),
            pytest.param(SILENT, panel_review.session_closed_note, id="no-answer"),
        ],
    )
    @pytest.mark.parametrize("question", ["delta", "plan-stop"])
    def test_a_question_without_a_valid_answer_leaves_the_reason_to_the_note(
        self, project: Path, question: panel_review.Question, answer: str | None, note: Callable[..., str]
    ) -> None:
        """Someone may have answered, so neither text says that nobody did; the server's note tells the two apart."""
        install_the_extension()
        panel = Panel("approve", answer)
        with panel.running():
            plan = call("change_plan", intent=INTENT, items=ITEMS).structured
            baseline = call("discover").structured["baseline"]
            if question == "plan-stop":
                ended = call("change_plan", close=plan["plan"])
                told, notes = ended.structured["next"], ended.texts[1:]
            else:
                ended = call(
                    "change_set",
                    baseline=baseline,
                    operations=[requirement("REQ_A"), requirement("REQ_B")],
                    plan_item=plan["next_item"],
                )
                *notes, told = ended.texts[1:]

        assert panel.kinds == ["plan", question]
        assert list(notes) == [note(question)]
        assert NO_VALID_ANSWER.search(told) and "note" in told and not NOBODY.search(told), told
        assert plan["next_item"] in told, "the plan stays open"
        assert call("discover").structured["baseline"] == baseline

    def test_approve_never_stops_a_plan(self, project: Path) -> None:
        install_the_extension()
        with Panel("approve", "approve").running():
            plan = call("change_plan", intent=INTENT, items=ITEMS).structured
            kept = call("change_plan", close=plan["plan"]).structured
        assert (kept["status"], kept["next_item"]) == ("declined", plan["next_item"])

    def test_without_an_extension_that_shows_it_a_plan_is_not_asked_about(self, project: Path) -> None:
        answer, texts = call("change_plan", intent=INTENT, items=ITEMS)
        assert answer["status"] == "declined"
        assert "extension must be updated" in texts[1]
        assert "note" in answer["next"], "the answer sends the agent to the note that gives the reason"
        # The two agree on the way on: the plan again, and for the agent no change set in its place.
        assert all(re.search(r"\bstate the plan again\b", told) for told in (answer["next"], texts[1]))
        assert "change set" not in texts[1]
        assert plan_records(project) == []

    def test_a_cancelled_plan_question_leaves_no_plan_and_no_record(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        install_the_extension()
        ids = record_tool_call_ids(monkeypatch)

        def questions() -> list[Path]:
            return [path for path in pending_files() if path.name.endswith(".pending.json")]

        async def exercise() -> None:
            async with Client(server.mcp) as client:
                asked = asyncio.create_task(client.call_tool("change_plan", {"intent": INTENT, "items": ITEMS}))
                await until(lambda: bool(questions()))
                await client.cancel(the_one_tool_call(ids), reason="the user stopped the turn")
                with pytest.raises(Exception, match="(?i)cancel"):
                    await asked
                await until(lambda: not questions())

        asyncio.run(asyncio.wait_for(exercise(), timeout=30))
        assert server._PLANS._plans == {}
        assert plan_records(project) == []


async def until(reached: Any) -> None:
    """Wait at most ten seconds for *reached*."""
    deadline = time.monotonic() + 10
    while not reached():
        assert time.monotonic() < deadline, "the awaited state was not reached"
        await asyncio.sleep(0.01)


class TestACallThatDoesNotEndWell:
    def test_a_call_cancelled_after_the_approval_leaves_the_item_committed(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plan = state_plan(True)
        baseline = call("discover").structured["baseline"]
        approved, cancelled = threading.Event(), threading.Event()
        commit = engine_mod._commit

        def held(*arguments: Any) -> Any:
            approved.set()
            assert cancelled.wait(10)
            return commit(*arguments)

        monkeypatch.setattr(engine_mod, "_commit", held)
        ids = record_tool_call_ids(monkeypatch)

        async def exercise() -> None:
            async with Client(server.mcp, elicitation_handler=ScriptedHuman(True)) as client:
                arguments = {
                    "baseline": baseline,
                    "operations": [requirement("REQ_A"), requirement("REQ_B")],
                    "plan_item": plan["next_item"],
                }
                sent = asyncio.create_task(client.call_tool("change_set", arguments))
                await until(approved.is_set)
                await client.cancel(the_one_tool_call(ids), reason="the user stopped the turn")
                with pytest.raises(Exception, match="(?i)cancel"):
                    await sent
                cancelled.set()
                await until(lambda: server._PLANS.progress(plan["plan"]).committed == 1)

        asyncio.run(asyncio.wait_for(exercise(), timeout=30))
        assert has(project, "REQ_A", "REQ_B") == [True, True]
        monkeypatch.setattr(engine_mod, "_commit", commit)
        assert send(True, "REQ_C", token=f"{plan['plan']}/2").structured["status"] == "committed"

    def test_a_fault_between_two_files_tells_the_client_to_inspect_the_model(
        self, project: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        plan = state_plan(True)
        replace, calls = os.replace, []

        def failing(source: Any, target: Any, **more: Any) -> None:
            calls.append(target)
            if len(calls) == 2:
                raise OSError(28, "No space left on device", str(target))
            replace(source, target, **more)

        monkeypatch.setattr(os, "replace", failing)
        with pytest.raises(ToolError) as failed:
            send(True, "REQ_A", "REQ_B", token=plan["next_item"])
        message = str(failed.value)
        assert "inspect the model" in message and plan["plan"] in message
        assert str(project) not in message and "No space" not in message
        # What the client is not told is in the server's own log.
        assert any(
            record.exc_info is not None and "No space left on device" in str(record.exc_info[1])
            for record in caplog.records
            if record.name == server._LOGGER.name
        )
        assert plan_records(project)[-1] == ("change_plan_closed", "fault")

    def test_a_fault_without_a_plan_stays_masked_whole(self, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def failing(*_arguments: Any) -> None:
            raise OSError("/private/model is gone")

        monkeypatch.setattr(engine_mod, "_commit", failing)
        with pytest.raises(ToolError) as failed:
            send(True, "REQ_A")
        assert str(failed.value) == "Error calling tool 'change_set'"


#: The agent instructions that show a plan's two calls.
INSTRUCTIONS = (
    "packages/tools/src/swcraft_tools/templates/vehicle-architecture/.github/agents/swcraft-architect.agent.md",
    "packages/agent/src/swcraft_agent/agent-system-prompt.md",
)

#: What every Copilot session reads, with or without the agent profile.
COPILOT_INSTRUCTIONS = "packages/tools/src/swcraft_tools/templates/vehicle-architecture/.github/copilot-instructions.md"


def shown_calls(relative: str) -> list[dict[str, Any]]:
    """Every JSON block of the instructions at *relative*, parsed; indented blocks included."""
    text = (Path(__file__).resolve().parents[3] / relative).read_text(encoding="utf-8")
    return [json.loads(block) for block in re.findall(r"^ *```json\n(.*?)^ *```$", text, re.MULTILINE | re.DOTALL)]


@pytest.mark.parametrize("relative", INSTRUCTIONS)
def test_the_calls_the_instructions_show_are_accepted_as_they_stand(relative: str, project: Path) -> None:
    """The shown plan is approved and the shown change set commits its first item, the placeholders filled in."""
    calls = shown_calls(relative)
    (plan_call,) = [shown for shown in calls if "items" in shown]
    (item_call,) = [shown for shown in calls if "plan_item" in shown]
    plan = call_reviewed(ScriptedHuman(True), "change_plan", **plan_call).structured
    assert plan["status"] == "approved", plan

    filled = {"baseline": call("discover").structured["baseline"], "plan_item": plan["next_item"]}
    human = ScriptedHuman(True)
    result = call_reviewed(human, "change_set", **item_call | filled)

    assert result.structured["status"] == "committed", result
    assert f"{plan['plan']}/2" in result.texts[1]
    (question,) = human.questions
    assert "WARNING:" not in question, "the shown change set does not match its item"


#: Where an assistant or the user is told which changes may stay whole; the other profiles share the template's body.
WHOLE_REASON_SITES = (
    *INSTRUCTIONS,
    COPILOT_INSTRUCTIONS,
    "docs/guide/assistant.md",
    "docs/guide/vscode.md",
)

#: The two changes an item may hold whole, each as any wording of it has to name it.
WHOLE_REASON_CASES = {
    "a rename with its references": re.compile(r"\brenam(?:e|ing)\b[^.]*\breferences?\b"),
    "an import of a component": re.compile(r"\bimport_component\b|\bimport(?:ing)?\b[^.]*\bcomponent\b"),
}


def cases_named(text: str) -> set[str]:
    return {case for case, names_it in WHOLE_REASON_CASES.items() if names_it.search(text)}


def test_the_refusal_and_the_tool_name_the_two_changes_that_may_stay_whole(project: Path) -> None:
    refused = send(None, *(f"REQ_{number}" for number in range(11))).structured["message"]
    _, _, cases = refused.partition("whole_reason: ")
    assert [cases_named(case) for case in cases.split(", or ")] == [{case} for case in WHOLE_REASON_CASES]

    (tool,) = [tool for tool in list_tools() if tool.name == "change_plan"]
    _, _, described = json.dumps(tool.inputSchema).partition("whole_reason")
    assert cases_named(described) == set(WHOLE_REASON_CASES)


@pytest.mark.parametrize("relative", WHOLE_REASON_SITES)
def test_the_instructions_and_the_guide_name_the_cases_of_the_refusal(relative: str) -> None:
    """One paragraph says that a change cannot be divided and names both. A third case named there is not seen."""
    text = (Path(__file__).resolve().parents[3] / relative).read_text(encoding="utf-8")
    paragraphs = [" ".join(paragraph.split()) for paragraph in re.split(r"\n\s*\n|\n(?=[-*] )", text)]
    named = [cases_named(paragraph) for paragraph in paragraphs if "divided" in paragraph]
    assert set(WHOLE_REASON_CASES) in named, named


#: What the server's answer to a stated plan tells the agent to do, as any wording of it has to say it: the status,
#: then the way on.
PLAN_ANSWER_RULES = {
    "the user said no": re.compile(r"\bdeclined\b.*\buser\b.*\bwhat to change\b.*\bstate the plan again\b", re.I),
    "no valid answer": re.compile(r"\bdeclined\b.*\bno(?:body)?\b.*\bvalid answer\b.*\bstop\b", re.I),
    "nobody can be asked": re.compile(
        r"\bstaged\b(?=.*\bnobody\b).*\bwhole change\b[^.]*\bone change_set\b[^.]*\bwithout plan_item\b", re.I
    ),
    "a staged item is not in the model": re.compile(r"\bnot\b[^.]*\bitem by item\b[^.]*\bnot in the model\b", re.I),
    "not in pieces": re.compile(
        r"\bdeclined\b.*\b(?:do not|never)\b[^.]*\bsmaller change sets\b[^.]*\bwithout a plan\b", re.I
    ),
    "a part the user asks for": re.compile(r"\buser\b[^.]*\basks?\b[^.]*\bsmall\b[^.]*\bone change set\b", re.I),
}


def rules_told(answer: str) -> set[str]:
    """The :data:`PLAN_ANSWER_RULES` that *answer* states."""
    return {rule for rule, states_it in PLAN_ANSWER_RULES.items() if states_it.search(answer)}


@pytest.mark.parametrize("relative", [*INSTRUCTIONS, COPILOT_INSTRUCTIONS])
def test_the_instructions_name_each_status_of_a_stated_plan(relative: str) -> None:
    """From the token of the next item to the call that closes a plan. Not reached: what is said of a status."""
    text = (Path(__file__).resolve().parents[3] / relative).read_text(encoding="utf-8")
    section = re.search(r"^[^\n]*`next_item`.*?(?:\{\"close\"|`close`)", text, re.DOTALL | re.MULTILINE)
    assert section is not None, "the instructions name no token or no way to close a plan"
    assert {"approved", "declined", "staged", "plan_item"} <= set(re.findall(r"`(\w+)`", section[0]))


def test_each_answer_to_a_stated_plan_tells_its_rules(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    refused = {"not in pieces", "a part the user asks for"}

    def told(answer: dict[str, Any]) -> set[str]:
        return rules_told(f"{answer['status']}: {answer['next']}")

    assert told(state_plan(False)) == {"the user said no", *refused}
    assert told(call("change_plan", intent=INTENT, items=ITEMS).structured) == {"no valid answer", *refused}
    set_mode(monkeypatch, server.REVIEW_STAGE_ONLY)
    staged = {"nobody can be asked", "a staged item is not in the model"}
    assert told(call("change_plan", intent=INTENT, items=ITEMS).structured) == staged
