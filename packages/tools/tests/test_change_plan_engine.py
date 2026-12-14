"""The engine under a host's change plans: which refusal a change set gets, and what becomes of an item.

Every test drives ``handle_request`` over a real project, so an item is settled by the same commit path a
user's change takes. The rules themselves are ``test_change_plans.py``'s.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from repo_paths import REPO_ROOT
from swcraft_tools import session as session_mod
from swcraft_tools.auditor import AuditLog
from swcraft_tools.editing import engine as engine_mod
from swcraft_tools.editing import plan_review as plan_review_mod
from swcraft_tools.editing.address import Address
from swcraft_tools.editing.audit import (
    AUDIT_FILENAME,
    CHANGE_PLAN_CLOSED,
    CHANGE_SET_ABANDONED,
    CHANGE_SET_APPROVED,
    CHANGE_SET_COMMIT_INTENT,
    CHANGE_SET_COMMITTED,
    CHANGE_SET_REJECTED,
    CHANGE_SET_STAGED,
    ChangeSetAuditor,
    block_is_complete,
    commit_block,
    plan_auditor_for,
)
from swcraft_tools.editing.authorization import ApprovalDecision
from swcraft_tools.editing.change_plans import PlanBook, PlanProgress
from swcraft_tools.editing.diagnosis import UndiagnosedInconsistency
from swcraft_tools.editing.engine import ChangeSetProposal, HostChannel, ReviewBoundary, handle_request
from swcraft_tools.editing.plan_review import PlannedItem, ReviewLimit, StatedPlan
from swcraft_tools.editing.protocol import CreateOperation, ErrorResult
from swcraft_tools.project import require_project
from swcraft_tools.session import AuditReplayError, CommitPreflightError, UnexplainedChangeError

LIMIT = ReviewLimit()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "basic"
    shutil.copytree(REPO_ROOT / "examples" / "basic", root, ignore=shutil.ignore_patterns("dist", "views"))
    return root


def requirement(name: str, **fields: Any) -> dict[str, Any]:
    """The ``create`` of one requirement."""
    value = {"id": name, "title": name, "description": f"The system shall do {name}.", "req_type": "req", "version": 1}
    return {
        "operation": "create",
        "address": {"layer": "requirements", "element": name},
        "value": {**value, "source": "architecture", **fields},
    }


def declare_a_mapped_type(project: Path) -> None:
    """The type ``Temp_C``, the interface ``ITemp`` speaking it and the one mapping set a ``complete`` can add."""
    model = project / "model"
    for path, text in {
        "data_types/application/Temp_C.yaml": "name: Temp_C\nkind: application_type\n",
        "data_types/mapping_sets/Thermal.yaml": (
            "name: Thermal\nmaps:\n  - application: Temp_C\n    implementation: float32\n"
        ),
        "interfaces/ITemp.yaml": (
            "name: ITemp\nkind: sender_receiver\ndata_elements:\n  - name: t\n    application_type: Temp_C\n"
        ),
    }.items():
        (model / path).write_text(text, encoding="utf-8", newline="\n")


def item(title: str, *names: str, layer: str = "requirements", whole_reason: str | None = None) -> PlannedItem:
    return PlannedItem(title, tuple(Address(layer, name) for name in names), whole_reason)


#: Two items; the first writes two files, so that a fault can fall between them.
PLAN = StatedPlan("Add three requirements", (item("The first two", "REQ_A", "REQ_B"), item("The last", "REQ_C")))
FIRST = (requirement("REQ_A"), requirement("REQ_B"))


def opened(book: PlanBook, plan: StatedPlan = PLAN) -> PlanProgress:
    with book.stating(plan) as question:
        question.is_approved = True
    return question.progress


def answer(*, approved: bool = True, safety: bool = False, stopped: bool = False) -> ReviewBoundary:
    """A review boundary with one fixed answer."""

    def review(proposal: ChangeSetProposal) -> ApprovalDecision:
        return ApprovalDecision(
            proposal.change_set_id, proposal.baseline, approved=approved, safety_approved=safety, stopped=stopped
        )

    return review


class Chat:
    """One chat of a host that keeps change plans."""

    def __init__(self, project: Path, book: PlanBook | None = None) -> None:
        self.project = project
        self.book = PlanBook(LIMIT) if book is None else book
        self.notes: list[str] = []

    def send(
        self,
        *operations: dict[str, Any],
        token: str | None = None,
        review: ReviewBoundary | None = None,
        scope: list[dict[str, Any]] | None = None,
        **request: Any,
    ) -> dict[str, Any]:
        baseline = handle_request({"operation": "discover", "form": "baseline"}, project=self.project)["baseline"]
        return handle_request(
            {"operation": "change_set", "baseline": baseline, "operations": list(operations), **request},
            project=self.project,
            host=HostChannel(
                approved_scope=scope,
                review=answer() if review is None else review,
                notes=self.notes.append,
                plans=self.book,
                plan_item=token,
            ),
        )

    def now(self, plan: PlanProgress) -> PlanProgress:
        progress = self.book.progress(plan.plan_id)
        assert progress is not None
        return progress

    def has(self, *names: str) -> list[bool]:
        return [(self.project / "model/requirements" / f"{name}.yaml").exists() for name in names]

    def records(self, *operations: str) -> list[dict[str, Any]]:
        entries = AuditLog(str(self.project / "dist" / AUDIT_FILENAME)).get_entries()
        return [entry for entry in entries if not operations or entry["operation"] in operations]


@pytest.fixture
def chat(project: Path) -> Chat:
    return Chat(project)


def assert_open(chat: Chat, plan: PlanProgress) -> None:
    """Item 1 can be sent again, and no record says that the plan ended."""
    progress = chat.now(plan)
    assert progress.closed is None and progress.committed == 0 and progress.next_item == plan.next_item
    assert chat.records(CHANGE_PLAN_CLOSED) == []


class TestAnItemThatIsCarriedOut:
    def test_the_items_are_committed_in_order_and_the_last_one_finishes_the_plan(self, chat: Chat) -> None:
        plan = opened(chat.book)
        assert chat.send(*FIRST, token=plan.next_item)["status"] == "committed"
        assert chat.now(plan).states == ("committed", "open")
        assert chat.records(CHANGE_PLAN_CLOSED) == []

        assert chat.send(requirement("REQ_C"), token=chat.now(plan).next_item)["status"] == "committed"
        assert chat.now(plan).closed == "finished"
        (closed,) = chat.records(CHANGE_PLAN_CLOSED)
        assert closed["args"] == {
            "plan_id": plan.plan_id,
            "intent": PLAN.intent,
            "titles": ["The first two", "The last"],
            "whole_reasons": [None, None],
            "reason": "finished",
            "committed": 2,
        }

    @pytest.mark.parametrize(
        ("token", "sentence"),
        [("/2", "cannot start before"), ("/9", "no item"), ("x", "no plan item")],
        ids=["later", "no-such-item", "unknown-plan"],
    )
    def test_a_token_that_is_not_current_is_refused_before_anything_is_staged(
        self, chat: Chat, token: str, sentence: str
    ) -> None:
        plan = opened(chat.book)
        refused = chat.send(requirement("REQ_C"), token=plan.plan_id + token)
        assert (refused["error"], refused["failure_class"]) == ("plan-required", "invalid")
        assert sentence in refused["message"]
        assert ErrorResult.from_json(refused).to_json() == refused
        assert [entry["operation"] for entry in chat.records()] == [CHANGE_SET_REJECTED]
        assert_open(chat, plan)

    def test_a_committed_items_token_is_refused(self, chat: Chat) -> None:
        plan = opened(chat.book)
        chat.send(*FIRST, token=plan.next_item)
        refused = chat.send(requirement("REQ_C"), token=plan.next_item)
        assert refused["error"] == "plan-required"
        assert f"{plan.plan_id}/2" in refused["message"]

    def test_the_note_of_each_outcome_names_the_next_token(self, chat: Chat) -> None:
        plan = opened(chat.book)
        chat.send(*FIRST, token=plan.next_item, review=answer(approved=False))
        rejected = chat.notes.pop()
        assert chat.send(requirement("REQ_A", version="x"), token=plan.next_item)["error"] == "schema-violation"
        refused = chat.notes.pop()
        chat.send(*FIRST, token=plan.next_item)
        committed = chat.notes.pop()
        chat.send(requirement("REQ_C"), token=f"{plan.plan_id}/2", review=answer(approved=False, stopped=True))
        stopped = chat.notes.pop()

        assert chat.notes == []
        assert f'"{plan.plan_id}/1"' in rejected and "ask what to change" in rejected
        assert f'"{plan.plan_id}/1"' in refused and "ask what to change" not in refused
        assert f'"{plan.plan_id}/2"' in committed
        assert "stopped the plan" in stopped and "plan_item" not in stopped

    def test_an_item_in_review_is_refused_to_another_call(self, chat: Chat) -> None:
        plan = opened(chat.book)
        meanwhile: list[dict[str, Any]] = []

        def review(proposal: ChangeSetProposal) -> ApprovalDecision:
            meanwhile.append(chat.send(*FIRST, token=plan.next_item))
            meanwhile.append(chat.send(requirement("REQ_A")))
            return ApprovalDecision(proposal.change_set_id, proposal.baseline, approved=True)

        assert chat.send(*FIRST, token=plan.next_item, review=review)["status"] == "committed"
        assert [refused["error"] for refused in meanwhile] == ["plan-required"] * 2
        assert all("is in review" in refused["message"] for refused in meanwhile)

    def test_it_may_change_an_element_of_another_open_plan_with_a_warning(self, chat: Chat) -> None:
        plan = opened(chat.book)
        other = opened(chat.book, StatedPlan("Another chat", (item("Its own", "REQ_X"),)))
        assert chat.send(requirement("REQ_X"))["error"] == "plan-required"
        warnings: list[str] = []

        def review(proposal: ChangeSetProposal) -> ApprovalDecision:
            text = plan_review_mod.change_set_review(proposal, LIMIT, value_budget=None).text
            warnings.extend(line for line in text.splitlines() if "REQ_X" in line and "belongs to no item" in line)
            return ApprovalDecision(proposal.change_set_id, proposal.baseline, approved=True)

        response = chat.send(*FIRST, requirement("REQ_X"), token=plan.next_item, review=review)
        assert response["status"] == "committed", response
        assert len(warnings) == 1
        assert chat.has("REQ_X") == [True]
        assert_open(chat, other)

    def test_complete_runs_twice_under_one_claim(self, chat: Chat) -> None:
        declare_a_mapped_type(chat.project)
        plan = opened(chat.book, StatedPlan("Add a logger", (item("The logger", "Logger", layer="swc"),)))
        logger = {
            "name": "Logger",
            "group": "example",
            "type": "application",
            "ports": [{"name": "rTemp", "direction": "require", "interface": "ITemp"}],
            "memory": {"RAM0": 0},
            "handle_termination_and_restart": "no_support",
        }
        seen: list[PlanProgress | None] = []

        def review(proposal: ChangeSetProposal) -> ApprovalDecision:
            seen.append(proposal.plan)
            return ApprovalDecision(proposal.change_set_id, proposal.baseline, approved=True)

        response = chat.send(
            {"operation": "create", "address": {"layer": "swc", "element": "Logger"}, "value": logger},
            token=plan.next_item,
            review=review,
            complete=True,
        )
        assert response["status"] == "committed"
        assert response["delta"][0]["origin"] == "client_and_server"
        assert [progress.in_review for progress in seen if progress is not None] == [1]
        assert chat.now(plan).closed == "finished"

    def test_a_completed_set_that_is_refused_leaves_the_item_open(
        self, chat: Chat, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plan = opened(chat.book)
        # The second run adds a member to an element that is not there, so it is refused for that and not for the first.
        repair = CreateOperation(Address.from_json(link("REQ_NONE", "REQ_A@1")), "REQ_A@1")
        monkeypatch.setattr(engine_mod, "_completion_operations", lambda *_: (repair,))
        runs: list[int] = []
        change_set = engine_mod._change_set

        def counted(*arguments: Any, **named: Any) -> Any:
            runs.append(1)
            return change_set(*arguments, **named)

        monkeypatch.setattr(engine_mod, "_change_set", counted)
        broken = requirement("REQ_A", derived_from=["REQ_LOST@1"])
        refused = chat.send(broken, token=plan.next_item, complete=True)
        assert len(runs) == 2
        assert "REQ_LOST" in refused["message"]
        assert_open(chat, plan)


class TestAnItemThatIsNotCarriedOut:
    def test_a_rejected_item_is_open_again_and_can_be_redone(self, chat: Chat) -> None:
        plan = opened(chat.book)
        assert chat.send(*FIRST, token=plan.next_item, review=answer(approved=False))["status"] == "abandoned"
        assert_open(chat, plan)
        assert chat.send(*FIRST, token=plan.next_item)["status"] == "committed"

    def test_a_declined_safety_question_leaves_the_item_open(self, chat: Chat) -> None:
        plan = opened(chat.book, StatedPlan("Relax the core", (item("CORE0", "CORE0", layer="hardware"),)))
        address = {"layer": "hardware", "element": "CORE0", "path": [{"field": "threshold"}]}
        relax = {"operation": "update", "address": address, "value": 1.0}
        assert chat.send(relax, token=plan.next_item)["status"] == "abandoned"
        assert_open(chat, plan)
        assert chat.send(relax, token=plan.next_item, review=answer(safety=True))["status"] == "committed"

    def test_without_a_reviewer_the_item_stays_open(self, chat: Chat, project: Path) -> None:
        plan = opened(chat.book)
        baseline = handle_request({"operation": "discover", "form": "baseline"}, project=project)["baseline"]
        host = HostChannel(plans=chat.book, plan_item=plan.next_item)
        request = {"operation": "change_set", "baseline": baseline, "operations": list(FIRST)}
        assert handle_request(request, project=project, host=host)["status"] == "staged"
        assert_open(chat, plan)

    def test_the_answer_stop_closes_the_plan_and_keeps_what_is_committed(self, chat: Chat) -> None:
        plan = opened(chat.book)
        chat.send(*FIRST, token=plan.next_item)
        token = chat.now(plan).next_item
        stop = answer(approved=False, stopped=True)
        assert chat.send(requirement("REQ_C"), token=token, review=stop)["status"] == "abandoned"
        progress = chat.now(plan)
        assert (progress.closed, progress.states) == ("stopped", ("committed", "open"))
        assert chat.has("REQ_A", "REQ_B", "REQ_C") == [True, True, False]
        (closed,) = chat.records(CHANGE_PLAN_CLOSED)
        assert (closed["args"]["reason"], closed["args"]["committed"]) == ("stopped", 1)
        assert "stopped" in chat.records(CHANGE_SET_ABANDONED)[-1]["args"]["reason"]
        assert "stopped" in chat.send(requirement("REQ_C"), token=token)["message"]

    def test_stop_holds_when_its_record_cannot_be_written(self, chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
        plan = opened(chat.book)
        fail_record(monkeypatch, CHANGE_SET_APPROVED, OSError("injected"))
        with pytest.raises(OSError, match="injected"):
            chat.send(*FIRST, token=plan.next_item, review=answer(approved=False, stopped=True))
        assert chat.now(plan).closed == "stopped"

    def test_a_stop_taken_over_another_change_set_stops_nothing(self, chat: Chat) -> None:
        plan = opened(chat.book)

        def review(proposal: ChangeSetProposal) -> ApprovalDecision:
            return ApprovalDecision("cs-other", proposal.baseline, approved=False, stopped=True)

        with pytest.raises(RuntimeError):
            chat.send(*FIRST, token=plan.next_item, review=review)
        assert_open(chat, plan)

    def test_stop_without_a_plan_is_a_plain_no(self, chat: Chat) -> None:
        stop = answer(approved=False, stopped=True)
        assert chat.send(requirement("REQ_A"), review=stop)["status"] == "abandoned"
        assert "stopped" not in chat.records(CHANGE_SET_ABANDONED)[0]["args"]["reason"]

    def test_an_approval_cannot_also_stop(self) -> None:
        with pytest.raises(ValueError, match="stopped"):
            ApprovalDecision("cs-1", "rev1:aaaaaaaa", approved=True, stopped=True)

    def test_what_was_not_shown_cannot_be_approved(self) -> None:
        with pytest.raises(ValueError, match="unshown"):
            ApprovalDecision("cs-1", "rev1:aaaaaaaa", approved=True, unshown=True)

    def test_an_item_done_already_is_told_how_to_change_the_plan(self, chat: Chat) -> None:
        plan = opened(chat.book)
        assert chat.send(*FIRST, requirement("REQ_C"), token=plan.next_item)["status"] == "committed"

        assert chat.send(requirement("REQ_C"), token=f"{plan.plan_id}/2")["error"] == "identity-conflict"

        assert f'replaces: "{plan.plan_id}"' in chat.notes[-1] and f'close: "{plan.plan_id}"' in chat.notes[-1]

    def test_a_refused_change_set_leaves_the_item_open(self, chat: Chat) -> None:
        plan = opened(chat.book)
        refused = chat.send(requirement("REQ_A", derived_from=["REQ_NONE@1"]), token=plan.next_item)
        assert refused["error"] == "broken-reference"
        assert_open(chat, plan)

    def test_a_model_that_moved_during_the_review_leaves_the_item_open(self, chat: Chat) -> None:
        plan = opened(chat.book)

        def review(proposal: ChangeSetProposal) -> ApprovalDecision:
            (chat.project / "model" / "note.txt").write_text("moved", encoding="utf-8", newline="\n")
            return ApprovalDecision(proposal.change_set_id, proposal.baseline, approved=True)

        assert chat.send(*FIRST, token=plan.next_item, review=review)["error"] == "stale-baseline"
        assert_open(chat, plan)


def fail_record(monkeypatch: pytest.MonkeyPatch, operation: str, fault: BaseException) -> None:
    """*fault* raised in place of the record *operation*."""
    written = AuditLog.log_write

    def log_write(self: AuditLog, name: str, *args: Any, **kwargs: Any) -> Any:
        if name == operation:
            raise fault
        return written(self, name, *args, **kwargs)

    monkeypatch.setattr(AuditLog, "log_write", log_write)


def fail_call(monkeypatch: pytest.MonkeyPatch, owner: Any, name: str, fault: BaseException, at: int = 1) -> None:
    """*fault* raised by the call number *at* of ``owner.name``; the calls before it are carried out."""
    original = getattr(owner, name)
    calls = 0

    def call(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls >= at:
            raise fault
        return original(*args, **kwargs)

    monkeypatch.setattr(owner, name, call)


#: A fault at each step before a file is written.
BEFORE: dict[str, Callable[[pytest.MonkeyPatch], None]] = {
    "staging": lambda patch: fail_call(patch, engine_mod, "stage", OSError("injected")),
    "validation": lambda patch: fail_call(patch, engine_mod, "pass_d_findings", UndiagnosedInconsistency("injected")),
    "delta": lambda patch: fail_call(patch, engine_mod, "diff_snapshots", ValueError("injected")),
    "staged-record": lambda patch: fail_record(patch, CHANGE_SET_STAGED, OSError("injected")),
    "approval-record": lambda patch: fail_record(patch, CHANGE_SET_APPROVED, OSError("injected")),
    "preflight": lambda patch: fail_call(patch, session_mod, "_index_model_files", OSError("injected")),
    "replay-check": lambda patch: fail_call(patch, session_mod, "_rebase_entry", AuditReplayError("injected")),
    "intent-record": lambda patch: fail_record(patch, CHANGE_SET_COMMIT_INTENT, OSError("injected")),
    "first-file-not-reached": lambda patch: fail_call(patch, session_mod, "_staging_path", OSError("injected")),
}


class TestAFault:
    """A fault settles the item by what became of the files, never by how the call ended."""

    @pytest.mark.parametrize("step", BEFORE)
    def test_before_the_first_file_the_item_is_open_again(
        self, chat: Chat, monkeypatch: pytest.MonkeyPatch, step: str
    ) -> None:
        plan = opened(chat.book)
        with monkeypatch.context() as patch:
            BEFORE[step](patch)
            with pytest.raises((OSError, ValueError, RuntimeError)) as fault:
                chat.send(*FIRST, token=plan.next_item)
        if step in ("preflight", "intent-record"):
            assert isinstance(fault.value, CommitPreflightError)
        assert chat.has("REQ_A", "REQ_B") == [False, False]
        assert_open(chat, plan)
        assert chat.send(*FIRST, token=plan.next_item)["status"] == "committed"

    def test_an_interrupt_between_the_intent_and_the_first_file_leaves_the_item_open(
        self, chat: Chat, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plan = opened(chat.book)
        with monkeypatch.context() as patch:
            fail_call(patch, session_mod, "_staging_path", KeyboardInterrupt())
            with pytest.raises(KeyboardInterrupt):
                chat.send(*FIRST, token=plan.next_item)
        assert chat.records(CHANGE_SET_COMMIT_INTENT)
        assert_open(chat, plan)

    def test_an_interrupt_after_the_last_file_commits_the_item(
        self, chat: Chat, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plan = opened(chat.book)
        apply = session_mod._apply_model_delta

        def interrupted(*arguments: Any) -> Any:
            apply(*arguments)
            raise KeyboardInterrupt

        monkeypatch.setattr(session_mod, "_apply_model_delta", interrupted)
        with pytest.raises(KeyboardInterrupt):
            chat.send(*FIRST, token=plan.next_item)
        assert chat.has("REQ_A", "REQ_B") == [True, True]
        assert chat.now(plan).states == ("committed", "open")

    def test_a_commit_the_tripwire_refuses_leaves_the_item_open(
        self, chat: Chat, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plan = opened(chat.book)
        with monkeypatch.context() as patch:
            fail_call(patch, session_mod, "_require_explained", UnexplainedChangeError("injected"))
            assert chat.send(*FIRST, token=plan.next_item)["status"] == "abandoned"
        assert_open(chat, plan)
        assert chat.send(*FIRST, token=plan.next_item)["status"] == "committed"

    def test_a_cancelled_question_leaves_the_item_open(self, chat: Chat) -> None:
        plan = opened(chat.book)

        def review(proposal: ChangeSetProposal) -> ApprovalDecision:
            raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            chat.send(*FIRST, token=plan.next_item, review=review)
        assert_open(chat, plan)

    @pytest.mark.parametrize("fault", [OSError("injected"), KeyboardInterrupt()], ids=["error", "interrupt"])
    def test_between_two_files_the_plan_is_closed_and_says_to_inspect(
        self, chat: Chat, monkeypatch: pytest.MonkeyPatch, fault: BaseException
    ) -> None:
        plan = opened(chat.book)
        with monkeypatch.context() as patch:
            fail_call(patch, os, "replace", fault, at=2)
            with pytest.raises(type(fault)):
                chat.send(*FIRST, token=plan.next_item)
        assert sorted(chat.has("REQ_A", "REQ_B")) == [False, True]
        assert chat.now(plan).closed == "fault"
        (closed,) = chat.records(CHANGE_PLAN_CLOSED)
        assert (closed["args"]["reason"], closed["args"]["committed"]) == ("fault", 0)
        assert "inspect the model" in chat.notes[-1]
        assert "inspect the model" in chat.send(*FIRST, token=plan.next_item)["message"]

    def test_a_model_that_cannot_be_read_after_the_fault_counts_as_changed(
        self, chat: Chat, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plan = opened(chat.book)

        def unreadable(*_args: Any) -> Any:
            monkeypatch.setattr(engine_mod, "baseline_token", unreadable)
            raise PermissionError("injected")

        with monkeypatch.context() as patch:
            patch.setattr(session_mod, "_apply_model_delta", unreadable)
            with pytest.raises(PermissionError):
                chat.send(*FIRST, token=plan.next_item)
        assert chat.now(plan).closed == "fault"

    @pytest.mark.parametrize("step", ["replay", "completion-record"])
    def test_an_incomplete_trail_is_still_a_commit(
        self, chat: Chat, monkeypatch: pytest.MonkeyPatch, step: str
    ) -> None:
        plan = opened(chat.book)
        if step == "replay":
            fail_call(monkeypatch, AuditLog, "replay_entry", OSError("injected"))
        else:
            fail_record(monkeypatch, CHANGE_SET_COMMITTED, OSError("injected"))
        assert chat.send(*FIRST, token=plan.next_item)["status"] == "committed"
        assert chat.now(plan).states == ("committed", "open")

    @pytest.mark.parametrize("step", ["replay", "completion-record", "token"])
    def test_a_fault_after_the_last_file_commits_the_item(
        self, chat: Chat, monkeypatch: pytest.MonkeyPatch, step: str
    ) -> None:
        plan = opened(chat.book)
        if step == "replay":
            fail_call(monkeypatch, AuditLog, "replay_entry", RuntimeError("injected"))
        elif step == "completion-record":
            fail_call(monkeypatch, ChangeSetAuditor, "committed", RuntimeError("injected"))
        else:
            fail_call(monkeypatch, engine_mod, "baseline_token", RuntimeError("injected"))
        with pytest.raises(RuntimeError, match="injected"):
            chat.send(*FIRST, token=plan.next_item)
        assert chat.has("REQ_A", "REQ_B") == [True, True]
        assert chat.now(plan).states == ("committed", "open")

    def test_a_plan_record_that_cannot_be_written_takes_nothing_from_the_answer(
        self, chat: Chat, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plan = opened(chat.book, StatedPlan("Add one", (item("One", "REQ_A"),)))
        fail_record(monkeypatch, CHANGE_PLAN_CLOSED, OSError(28, "No space left on device", "/private/audit.jsonl"))
        assert chat.send(requirement("REQ_A"), token=plan.next_item)["status"] == "committed"
        assert chat.now(plan).closed == "finished"
        assert plan.plan_id in chat.notes[-1] and "/private" not in chat.notes[-1]


def derived(count: int) -> list[str]:
    return [f"REQ_D{number:02}" for number in range(count)]


class TestAChangeSetWithoutAToken:
    def test_over_the_limit_it_needs_a_plan_and_is_not_staged(self, chat: Chat) -> None:
        refused = chat.send(*(requirement(name) for name in derived(11)))
        assert refused["error"] == "plan-required"
        assert "change_plan" in refused["message"]
        assert [entry["operation"] for entry in chat.records()] == [CHANGE_SET_REJECTED]
        assert chat.send(*(requirement(name) for name in derived(10)))["status"] == "committed"

    def test_an_element_of_an_open_plan_needs_its_token(self, chat: Chat) -> None:
        plan = opened(chat.book)
        refused = chat.send(requirement("REQ_C"))
        assert refused["error"] == "plan-required"
        assert refused["addresses"] == [{"layer": "requirements", "element": "REQ_C"}]
        assert f'plan_item: "{plan.next_item}"' in refused["message"]
        assert chat.send(requirement("REQ_OTHER"))["status"] == "committed"

    def test_a_row_the_server_adds_cannot_reach_a_reserved_element(self, chat: Chat) -> None:
        connector = item("The connector", "Example_to_Consumer", layer="connectors")
        plan = opened(chat.book, StatedPlan("Rework the connector", (connector,)))
        asked: list[ChangeSetProposal] = []

        def review(proposal: ChangeSetProposal) -> ApprovalDecision:
            asked.append(proposal)
            return ApprovalDecision(proposal.change_set_id, proposal.baseline, approved=True)

        address = {"layer": "swc", "element": "ExampleConsumerSWC"}
        remove = {"operation": "remove", "address": address, "with_dependents": True}
        refused = chat.send(remove, review=review)
        assert refused["error"] == "plan-required"
        assert refused["addresses"] == [{"layer": "connectors", "element": "Example_to_Consumer"}]
        assert asked == []
        assert_open(chat, plan)

    def test_the_servers_rows_do_not_count_toward_the_limit(self, chat: Chat) -> None:
        ports = [{"name": f"rIn{number}", "direction": "require", "interface": "IExample"} for number in range(12)]
        for number, port in enumerate(ports):
            address = {
                "layer": "swc",
                "element": "ExampleConsumerSWC",
                "path": [{"field": "ports"}, {"member": port["name"]}],
            }
            connector = {
                "name": f"Extra{number}",
                "from": {"swc": "ExampleSWC", "port": "pOut"},
                "to": {"swc": "ExampleConsumerSWC", "port": port["name"]},
            }
            made = chat.send(
                {"operation": "create", "address": address, "value": port},
                {
                    "operation": "create",
                    "address": {"layer": "connectors", "element": connector["name"]},
                    "value": connector,
                },
            )
            assert made["status"] == "committed", made
        remove = {
            "operation": "remove",
            "address": {"layer": "swc", "element": "ExampleConsumerSWC"},
            "with_dependents": True,
        }
        removed = chat.send(remove, review=answer(safety=True))
        assert removed["status"] == "committed", removed
        assert len({(row["address"]["layer"], row["address"]["element"]) for row in removed["delta"]}) > 10

    def test_the_links_the_server_confirms_do_not_count_toward_the_limit(self, chat: Chat) -> None:
        names = derived(LIMIT.elements)
        assert chat.send(*(requirement(name) for name in names))["status"] == "committed"
        linked = chat.send(
            *(
                {
                    "operation": "create",
                    "address": {
                        "layer": "swc",
                        "element": "ExampleSWC",
                        "path": [{"field": "satisfies"}, {"member": f"{name}@1"}],
                    },
                    "value": f"{name}@1",
                }
                for name in names
            )
        )
        assert linked["status"] == "committed", linked

        raised = chat.send(
            *(
                {
                    "operation": "update",
                    "address": {"layer": "requirements", "element": name, "path": [{"field": "version"}]},
                    "value": 2,
                    "confirm_links": True,
                }
                for name in names
            )
        )
        assert raised["status"] == "committed", raised
        assert len({(row["address"]["layer"], row["address"]["element"]) for row in raised["delta"]}) > LIMIT.elements

    def test_what_complete_adds_does_not_count_toward_the_limit(self, chat: Chat) -> None:
        declare_a_mapped_type(chat.project)
        interfaces = ["ITemp", *["IExample"] * (LIMIT.operations - 1)]
        ports = [
            {"name": f"rIn{number}", "direction": "require", "interface": interface}
            for number, interface in enumerate(interfaces)
        ]
        response = chat.send(
            *(
                {
                    "operation": "create",
                    "address": {
                        "layer": "swc",
                        "element": "ExampleConsumerSWC",
                        "path": [{"field": "ports"}, {"member": port["name"]}],
                    },
                    "value": port,
                }
                for port in ports
            ),
            complete=True,
        )
        assert response["status"] == "committed", response
        assert len(response["delta"]) > LIMIT.operations
        assert [row["origin"] for row in response["delta"] if "origin" in row] == ["server"]

    def test_the_approved_scope_is_judged_first(self, chat: Chat) -> None:
        plan = opened(chat.book)
        assert chat.send(requirement("REQ_A"), scope=[])["error"] == "unauthorized-delta"
        assert chat.send(*FIRST, token=plan.next_item, scope=[])["error"] == "unauthorized-delta"
        assert_open(chat, plan)


class TestARenameWithTwelveReferrers:
    """One intent that cannot be divided: the remove, the create and every reference in one change set."""

    @pytest.fixture
    def rename(self, chat: Chat) -> tuple[dict[str, Any], ...]:
        names = derived(12)
        chat.send(requirement("REQ_OLD"))
        for part in (names[:6], names[6:]):
            chat.send(*(requirement(name, derived_from=["REQ_OLD@1"]) for name in part))
        references = [
            operation
            for name in names
            for operation in (
                {"operation": "remove", "address": link(name, "REQ_OLD@1")},
                {"operation": "create", "address": link(name, "REQ_NEW@1"), "value": "REQ_NEW@1"},
            )
        ]
        remove = {"operation": "remove", "address": {"layer": "requirements", "element": "REQ_OLD"}}
        return (remove, requirement("REQ_NEW"), *references)

    def plan(self, whole_reason: str | None) -> StatedPlan:
        return StatedPlan(
            "Rename", (item("Rename REQ_OLD", "REQ_OLD", "REQ_NEW", *derived(12), whole_reason=whole_reason),)
        )

    def test_without_a_reason_it_is_refused(self, chat: Chat, rename: tuple[dict[str, Any], ...]) -> None:
        plan = opened(chat.book, self.plan(None))
        refused = chat.send(*rename, token=plan.next_item)
        assert refused["error"] == "plan-required"
        assert "whole_reason" in refused["message"]
        assert chat.now(plan).next_item == plan.next_item

    def test_without_its_token_it_is_given_the_token_and_not_sent_to_a_second_plan(
        self, chat: Chat, rename: tuple[dict[str, Any], ...]
    ) -> None:
        plan = opened(chat.book, self.plan("one rename with its references"))
        refused = chat.send(*rename)
        assert refused["error"] == "plan-required"
        assert f'plan_item: "{plan.next_item}"' in refused["message"]
        assert "whole_reason" not in refused["message"]

    def test_with_a_reason_it_is_one_item(self, chat: Chat, rename: tuple[dict[str, Any], ...]) -> None:
        plan = opened(chat.book, self.plan("one rename with its references"))
        response = chat.send(*rename, token=plan.next_item)
        assert response["status"] == "committed", response
        assert chat.now(plan).closed == "finished"


def link(name: str, target: str) -> dict[str, Any]:
    return {"layer": "requirements", "element": name, "path": [{"field": "derived_from"}, {"member": target}]}


class TestAHostWithoutPlans:
    def test_a_large_change_set_is_answered_as_before(self, project: Path) -> None:
        baseline = handle_request({"operation": "discover", "form": "baseline"}, project=project)["baseline"]
        request = {
            "operation": "change_set",
            "baseline": baseline,
            "operations": [requirement(name) for name in derived(31)],
        }
        response = handle_request(request, project=project, host=HostChannel(review=answer()))
        assert response["status"] == "committed"
        chat = Chat(project)
        assert all("plan_item" not in entry["args"] for entry in chat.records())

    def test_a_token_is_refused(self, project: Path) -> None:
        baseline = handle_request({"operation": "discover", "form": "baseline"}, project=project)["baseline"]
        request = {"operation": "change_set", "baseline": baseline, "operations": [requirement("REQ_A")]}
        refused = handle_request(request, project=project, host=HostChannel(plan_item="pl-20261213T000000Z-000000/1"))
        assert refused["error"] == "plan-required"
        assert "without plan_item" in refused["message"]


class TestWhatTheReviewerIsShown:
    def test_an_items_review_holds_the_plan(self, chat: Chat) -> None:
        plan = opened(chat.book)
        texts: list[str] = []

        def review(proposal: ChangeSetProposal) -> ApprovalDecision:
            texts.append(plan_review_mod.change_set_review(proposal, LIMIT, value_budget=None).text)
            return ApprovalDecision(proposal.change_set_id, proposal.baseline, approved=False)

        chat.send(*FIRST, token=plan.next_item, review=review)
        chat.send(requirement("REQ_OTHER"), review=review)
        assert "Item 1 of 2: The first two" in texts[0]
        assert "exactly the 2 elements" in texts[0]
        assert "Item" not in texts[1]


class TestTheRecords:
    def test_every_record_of_an_item_names_it(self, chat: Chat) -> None:
        plan = opened(chat.book)
        chat.send(*FIRST, token=plan.next_item)
        chat.send(requirement("REQ_C"), token=plan.next_item)
        mine = [entry for entry in chat.records() if entry["operation"].startswith("change_set_")]
        assert {entry["operation"] for entry in mine} == {
            CHANGE_SET_STAGED,
            CHANGE_SET_APPROVED,
            CHANGE_SET_COMMIT_INTENT,
            CHANGE_SET_COMMITTED,
            CHANGE_SET_REJECTED,
        }
        assert {entry["args"]["plan_item"] for entry in mine} == {plan.next_item}

    def test_a_client_text_that_is_no_token_is_not_recorded(self, chat: Chat) -> None:
        chat.send(requirement("REQ_A"), token="anything at all")
        (rejected,) = chat.records(CHANGE_SET_REJECTED)
        assert "plan_item" not in rejected["args"]

    def test_another_chats_plan_records_leave_a_commit_block_complete(
        self, chat: Chat, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plans = plan_auditor_for(require_project(str(chat.project / "swcraft.yaml")))
        other = PlanBook(LIMIT)
        stopped = opened(other)
        with other.closing(stopped.plan_id) as question:
            question.is_stopped = True
        stopped = question.progress
        apply = session_mod._apply_model_delta

        def meanwhile(*args: Any) -> Any:
            plans.answered(stopped.plan_id, PLAN, approved=True)
            plans.answered(stopped.plan_id, PLAN, approved=False)
            plans.closed(stopped)
            return apply(*args)

        monkeypatch.setattr(session_mod, "_apply_model_delta", meanwhile)
        response = chat.send(requirement("REQ_OTHER"))
        entries = chat.records()
        operations = [entry["operation"] for entry in entries]
        start, end = operations.index(CHANGE_SET_COMMIT_INTENT), operations.index(CHANGE_SET_COMMITTED)
        assert sum(name.startswith("change_plan_") for name in operations[start:end]) == 3
        block = commit_block(entries, response["audit_ref"])
        assert block is not None and block_is_complete(block)

    @pytest.mark.parametrize(
        "foreign",
        [
            {"operation": "change_plan_opened", "args": {"plan_id": "pl-20261213T000000Z-000000"}},
            {"operation": CHANGE_PLAN_CLOSED, "args": {"target": "swc/example/ExampleSWC.yaml"}},
            {"operation": CHANGE_PLAN_CLOSED, "args": {"plan_id": ["pl-20261213T000000Z-000000"]}},
            {"operation": CHANGE_PLAN_CLOSED, "args": None},
        ],
        ids=["unknown-operation", "no-plan-id", "unreadable-plan-id", "no-args"],
    )
    def test_a_record_that_is_no_plans_record_stays_in_the_block(self, chat: Chat, foreign: dict[str, Any]) -> None:
        response = chat.send(requirement("REQ_OTHER"))
        entries = chat.records()
        start = [entry["operation"] for entry in entries].index(CHANGE_SET_COMMIT_INTENT)
        entries.insert(start + 1, foreign)
        block = commit_block(entries, response["audit_ref"])
        assert block is not None and not block_is_complete(block)

    def test_an_open_plan_has_no_closing_record(self, chat: Chat) -> None:
        plans = plan_auditor_for(require_project(str(chat.project / "swcraft.yaml")))
        with pytest.raises(ValueError, match="open"):
            plans.closed(opened(chat.book))
