"""``handle_plan_request``: what one ``change_plan`` call is answered, and what it records.

The host's way to ask is a function here; the same answers over the wire, on each review channel, are
``test_change_plan_tool.py``'s.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from repo_paths import REPO_ROOT
from swcraft_tools.auditor import AuditLog
from swcraft_tools.editing.audit import AUDIT_FILENAME
from swcraft_tools.editing.change_plans import PlanBook, PlanQuestion, StopQuestion
from swcraft_tools.editing.engine import HostChannel
from swcraft_tools.editing.plan_requests import PlanAnswer, handle_plan_request
from swcraft_tools.editing.plan_review import ReviewLimit
from swcraft_tools.project import require_project

ELEMENT = {"layer": "requirements", "element": "REQ_A"}
STATED = {"intent": "Add a requirement", "items": [{"title": "One", "elements": [ELEMENT]}]}


class Host:
    """One server process: its plans, its notes and the answers of its one person."""

    def __init__(self, root: Path, *answers: PlanAnswer, asks: bool = True, scope: Any = None) -> None:
        self.root = root
        self.project = require_project(root / "swcraft.yaml")
        self.answers = list(answers)
        self.asks = asks
        self.scope = scope
        self.questions: list[PlanQuestion | StopQuestion] = []
        self.notes: list[str] = []
        self.plans = PlanBook(ReviewLimit())

    def ask(self, question: PlanQuestion | StopQuestion) -> PlanAnswer:
        self.questions.append(question)
        return self.answers.pop(0)

    def send(self, **request: Any) -> dict[str, Any]:
        plans = self.plans if self.asks else None
        host = HostChannel(approved_scope=self.scope, scope_id="turn-1", notes=self.notes.append, plans=plans)
        return handle_plan_request(request, project=self.project, host=host, ask=self.ask if self.asks else None)

    def records(self) -> list[tuple[str, str, Any]]:
        log = self.root / "dist" / AUDIT_FILENAME
        if not log.exists():
            return []
        entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        return [(entry["operation"], entry["result"], entry.get("scope_id")) for entry in entries]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    copied = tmp_path / "basic"
    shutil.copytree(REPO_ROOT / "examples" / "basic", copied, ignore=shutil.ignore_patterns("dist", "views"))
    return copied


def test_an_approved_plan_answers_its_first_token_and_is_recorded_once(root: Path) -> None:
    host = Host(root, "yes")
    answer = host.send(**STATED)
    assert answer == {
        "status": "approved",
        "plan": host.questions[0].progress.plan_id,
        "items": [{"title": "One", "state": "open"}],
        "next_item": f"{host.questions[0].progress.plan_id}/1",
        "next": answer["next"],
    }
    assert host.records() == [("change_plan_approved", "approved", "turn-1")]


def test_the_record_of_a_plan_holds_each_items_reason_in_order(root: Path) -> None:
    whole = {"title": "Two", "elements": [{"layer": "requirements", "element": "REQ_B"}], "whole_reason": "One rename"}
    Host(root, "yes").send(intent="Two items", items=[*STATED["items"], whole])
    entry = json.loads((root / "dist" / AUDIT_FILENAME).read_text(encoding="utf-8"))
    assert entry["args"]["titles"] == ["One", "Two"]
    assert entry["args"]["whole_reasons"] == [None, "One rename"]


@pytest.mark.parametrize(("answer", "recorded"), [("no", ["declined"]), ("unanswered", [])])
def test_only_a_persons_no_is_recorded_as_one(root: Path, answer: PlanAnswer, recorded: list[str]) -> None:
    host = Host(root, answer)
    declined = host.send(**STATED)
    assert (declined["status"], declined["plan"], declined["next_item"]) == ("declined", None, None)
    assert [result for _, result, _ in host.records()] == recorded


#: The prohibition as any wording of it has to say it: no smaller change sets in the place of a plan.
NOT_IN_PIECES = re.compile(r"\b(?:do not|never)\b[^.]*\bsmaller change sets?\b[^.]*\bwithout\b[^.]*\bplan\b", re.I)

#: Its one exception, which is the user's to ask for: a small part goes as one change set.
THE_PART_ASKED_FOR = re.compile(r"\buser\b[^.]*\basks?\b[^.]*\bsmall\b[^.]*\bone change set\b", re.I)


@pytest.mark.parametrize("replacing", [False, True])
@pytest.mark.parametrize("answer", ["no", "unanswered"])
def test_a_plan_nobody_approved_is_not_to_be_carried_out_in_pieces(
    root: Path, answer: PlanAnswer, replacing: bool
) -> None:
    """The answer opens with what to do towards the user, forbids the detour and leaves a replaced plan usable.

    Beside the prohibition stands its exception, a small part the user asks for. What it does not reach: whether
    an agent follows it. The server accepts the smaller change sets.
    """
    host = Host(root, "yes", answer)
    old = host.send(**STATED)
    beside = [{"title": "Two", "elements": [{"layer": "requirements", "element": "REQ_B"}]}]
    request = {**STATED, "replaces": old["plan"]} if replacing else {"intent": "Another", "items": beside}
    following = host.send(**request)["next"]
    steps = re.split(r"(?<=\.) ", following)

    assert re.match(r"(?:ask|tell) the user\b", steps[0], re.I), following
    (forbidden,) = [step for step in steps if NOT_IN_PIECES.search(step)]
    (stated_again,) = [step for step in steps if re.search(r"\bstate\b.*\bagain\b", step, re.I)]
    assert [steps.index(step) for step in steps if THE_PART_ASKED_FOR.search(step)] == [steps.index(forbidden) + 1]
    stops = [step for step in steps if re.search(r"\bstop\b", step, re.I)]
    if answer == "no":
        assert not stops and steps.index(stated_again) < steps.index(forbidden), following
    else:
        assert "note" in steps[0] and steps.index(stops[0]) < steps.index(forbidden), following
        assert not re.search(r"\b(?:nobody|no one|no human)\b", following, re.I), "a person may have answered"
        assert "user" in stated_again, "there is no valid answer, so the plan is stated again on the user's word alone"

    # The plan that stays open is told last and apart, so that the prohibition does not seem to speak of its items.
    assert [step for step in steps if old["plan"] in step] == (steps[-1:] if replacing else [])
    assert host.plans.progress(old["plan"]).next_item == old["next_item"]


@pytest.mark.parametrize(
    ("answer", "status", "recorded"),
    [("yes", "closed", ["stopped"]), ("no", "declined", []), ("unanswered", "declined", [])],
)
def test_a_plan_is_stopped_by_a_yes_alone(root: Path, answer: PlanAnswer, status: str, recorded: list[str]) -> None:
    host = Host(root, "yes", answer)
    plan = host.send(**STATED)
    closed = host.send(close=plan["plan"])
    assert (closed["status"], closed["plan"]) == (status, plan["plan"])
    assert closed["next_item"] == (None if status == "closed" else plan["next_item"])
    assert [result for _, result, _ in host.records()][1:] == recorded
    if answer == "unanswered":
        why = closed["next"].split(". ")[0]
        assert re.search(r"\bno valid answer\b.*\bstays open\b.*\bnote\b", why), why
        assert not re.search(r"\b(?:nobody|no one|no human)\b", closed["next"], re.I), "a person may have answered"


def test_a_replaced_plan_is_closed_and_recorded(root: Path) -> None:
    host = Host(root, "yes", "yes")
    old = host.send(**STATED)["plan"]
    assert host.send(**STATED, replaces=old)["status"] == "approved"
    assert host.plans.progress(old).closed == "replaced"
    assert [result for _, result, _ in host.records()] == ["approved", "approved", "replaced"]


def test_a_host_that_asks_nobody_keeps_no_plan(root: Path) -> None:
    host = Host(root, asks=False)
    many = [{"layer": "requirements", "element": f"REQ_{number}"} for number in range(11)]
    staged = host.send(intent="Many", items=[{"title": "All", "elements": many}])
    assert (staged["status"], staged["plan"], staged["next_item"]) == ("staged", None, None)
    whole, *_ = staged["next"].split(". ")
    assert re.search(r"\bwhole change\b.*\bone change_set\b.*\bwithout plan_item\b", whole), staged["next"]
    assert "each item" not in staged["next"], "an item staged on its own is not in the model for the next one"
    for request in ({**STATED, "replaces": "pl-1"}, {"close": "pl-1"}):
        assert host.send(**request)["error"] == "plan-required"
    assert host.records() == []


@pytest.mark.parametrize(
    "request_", [{}, {"replaces": "pl-1"}, {**STATED, "close": "pl-1"}, {"close": "pl-1", "replaces": "pl-1"}]
)
def test_the_two_shapes_of_a_call_exclude_each_other(root: Path, request_: dict[str, Any]) -> None:
    host = Host(root)
    assert host.send(**request_)["error"] == "schema-violation"
    assert host.questions == []


@pytest.mark.parametrize("plan_id", [5, 0, ["pl-1"], {"id": "pl-1"}, True])
@pytest.mark.parametrize("argument", ["replaces", "close"])
@pytest.mark.parametrize("asks", [True, False])
def test_a_plan_id_that_is_no_text_is_refused_like_every_malformed_argument(
    root: Path, argument: str, plan_id: Any, asks: bool
) -> None:
    host = Host(root, asks=asks)
    refused = host.send(**({**STATED} if argument == "replaces" else {}), **{argument: plan_id})
    assert (refused["response"], refused["error"]) == ("error", "schema-violation")
    assert f"`{argument}`" in refused["message"]
    assert host.questions == [] and host.records() == []


def test_the_approved_scope_bounds_a_plan(root: Path) -> None:
    refused = Host(root, scope=[]).send(**STATED)
    assert (refused["error"], refused["addresses"]) == ("unauthorized-delta", [ELEMENT])
    malformed = Host(root, scope=[{"operation": "create"}]).send(**STATED)
    assert malformed["response"] == "error"


def test_an_answer_stands_when_its_record_cannot_be_written(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unwritable(self: AuditLog, *_arguments: Any, **_named: Any) -> None:
        raise OSError(28, "No space left on device", str(root / "dist" / AUDIT_FILENAME))

    monkeypatch.setattr(AuditLog, "log_write", unwritable)
    host = Host(root, "yes")
    assert host.send(**STATED)["status"] == "approved"
    (note,) = host.notes
    assert "could not be written" in note and str(root) not in note
