"""``swcraft links apply``: the store's approvals as Apply's source, through Apply's own staged path.

The model is the working cycle's (:func:`link_store_support.store_model`), its requirements written by the product's
own import; the store is written by the store's own writer, except a file broken or held on purpose. Each case reads
the plan, the run or the command line, and compares the bytes of the whole project where nothing may move.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from cli_projects import assert_the_pin_refusal
from cli_runner import run_swcraft
from link_store_support import (
    COLLIDING_DOCUMENTS,
    GONE,
    OUTSIDE,
    P_FLOW,
    PLANT,
    PLATFORM,
    PUMP,
    TASK,
    approval,
    imported_project,
    proposal,
    write_approvals,
    write_store,
)
from swcraft_tools import trace_apply
from swcraft_tools.link_identity import NEVER_LINKED
from swcraft_tools.markdown_cells import inline_literal
from swcraft_tools.project import SwcraftProject
from swcraft_tools.requirement_links import (
    DEAD_LOCK_SECONDS,
    PROPOSALS_SUFFIX,
    StemCollisionError,
    StoreFileError,
    StoreWriteRefusal,
    document_stem,
    lock_name,
    store_directory,
)
from swcraft_tools.trace_address import TargetAddress
from swcraft_tools.trace_apply import (
    ACCEPT,
    ALREADY_DONE,
    APPLIED_EARLIER,
    CONFIRM,
    PLANNED,
    STALE,
    VERSION_MOVED,
    ApplyPlan,
    Item,
    TraceApplyError,
    plan_links_apply,
    run_links_apply,
)
from swcraft_tools.yaml_load import load_yaml_document
from trace_models import CYCLE_REQUIREMENTS, approvals_file, cycle_need, failing_replace, tree

VALVE = {"kind": "swc", "owner": None, "name": "Valve"}
PLANT_COMPOSITION = {"kind": "composition", "owner": None, "name": "Plant"}
PLANT_FILE = f"requirement-links/{document_stem(PLANT)}.approvals.json"
PLATFORM_FILE = f"requirement-links/{document_stem(PLATFORM)}.approvals.json"
PUMP_FILE = "model/swc/app/Pump.yaml"
SUMMARY = re.compile(
    r"^Summary: \d+ written, \d+ confirmed, \d+ rejected, \d+ already done, \d+ stale, \d+ not written, "
    r"\d+ undecided; \d+ files$"
)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> SwcraftProject:
    return imported_project(tmp_path / "project", monkeypatch, capsys)


def _root(project: SwcraftProject) -> Path:
    return Path(project.resolved_project_root)


def _manifest(project: SwcraftProject) -> str:
    return str(_root(project) / "swcraft.yaml")


def _edit(project: SwcraftProject, relative: str, change: Callable[[dict[str, Any]], None]) -> None:
    """Change the element file at *relative* below the model root through *change(document)*."""
    path = Path(project.resolved_model_root) / relative
    document = load_yaml_document(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")


def _satisfies(project: SwcraftProject, relative: str) -> list[str]:
    return list(
        load_yaml_document((Path(project.resolved_model_root) / relative).read_text(encoding="utf-8")).get(
            "satisfies", []
        )
    )


def _one(plan: ApplyPlan) -> Item:
    (item,) = plan.items
    return item


def _age_past_dead(lock: Path) -> None:
    """Make *lock* (created if absent) older than a live writer's: a dead run's."""
    if not lock.exists():
        lock.write_bytes(b"")
    moment = time.time() - DEAD_LOCK_SECONDS - 5
    os.utime(lock, (moment, moment))


def _approvals(project: SwcraftProject, file: str) -> list[dict[str, Any]]:
    return list(json.loads((_root(project) / file).read_bytes())["approvals"])


# ---------------------------------------------------------------------------
# The re-check, one row each
# ---------------------------------------------------------------------------


class TestTheRecheck:
    def test_an_approval_is_planned_as_its_requirement_at_its_current_version(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        item = _one(plan_links_apply(project))
        assert (item.outcome, item.member, item.file, item.pointer) == (PLANNED, "PL-3@1", PLANT_FILE, "/approvals/0")
        assert item.target == TargetAddress("swc", None, "Valve")

    def test_a_requirement_gone_is_stale(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        (Path(project.resolved_model_root) / "requirements" / "PL-3.yaml").unlink()
        item = _one(plan_links_apply(project))
        assert (item.outcome, item.reason, item.marked) == (STALE, "PL-3 is no longer in the model", False)

    def test_a_requirement_declared_twice_is_stale(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        requirements = Path(project.resolved_model_root) / "requirements"
        (requirements / "Copy.yaml").write_bytes((requirements / "PL-3.yaml").read_bytes())
        item = _one(plan_links_apply(project))
        assert (item.outcome, item.reason, item.marked) == (STALE, "PL-3 is declared twice", False)

    @pytest.mark.parametrize(
        ("change", "reason"),
        [
            ({"title": "Valve cap"}, "PL-3 changed since you approved it (same version)"),
            (
                {"version": 2, "description": "The Valve shall cap the flow."},
                "PL-3 changed since you approved it (now version 2)",
            ),
        ],
        ids=["same version", "new version"],
    )
    def test_a_requirement_changed_since_its_approval_is_stale(
        self, project: SwcraftProject, change: dict[str, Any], reason: str
    ) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        _edit(project, "requirements/PL-3.yaml", lambda document: document.update(change))
        item = _one(plan_links_apply(project))
        assert (item.outcome, item.reason, item.marked) == (STALE, reason, True)

    def test_a_changed_set_of_parents_is_stale_and_a_parent_version_alone_is_not(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        project = imported_project(tmp_path / "project", monkeypatch, capsys)
        write_store(project, PLANT, [approval(project, "PL-2", VALVE)], [])
        _edit(project, "requirements/PL-2.yaml", lambda document: document.update(derived_from=["PL-1@9"]))
        assert _one(plan_links_apply(project)).outcome == PLANNED
        _edit(project, "requirements/PL-2.yaml", lambda document: document.update(derived_from=["PL-1", "PL-3"]))
        item = _one(plan_links_apply(project))
        assert (item.outcome, item.reason) == (STALE, "PL-2 changed since you approved it (same version)")

    def test_a_new_baseline_alone_leaves_the_approval_current(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        _edit(project, "requirements/PL-3.yaml", lambda document: document.update(baseline="Baseline-2"))
        assert _one(plan_links_apply(project)).outcome == PLANNED

    def test_a_stub_requirement_is_stale_and_marked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A hand-made approval of the stub the import made for a missing parent: never linked, never offered."""
        needs = [
            cycle_need(row[0], **({"derived_from": ["XX-9"]} if row[0] == "PL-2" else {})) for row in CYCLE_REQUIREMENTS
        ]
        project = imported_project(tmp_path / "project", monkeypatch, capsys, needs)
        write_store(project, None, [approval(project, "XX-9", VALVE)], [])
        item = _one(plan_links_apply(project))
        reason = "XX-9 is a stub requirement, which is never linked"
        assert (item.outcome, item.reason, item.marked) == (STALE, reason, True)

    def test_a_requirement_moved_to_another_document_is_stale(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        _edit(project, "requirements/PL-3.yaml", lambda document: document.update(document=PLATFORM))
        item = _one(plan_links_apply(project))
        assert (item.outcome, item.reason, item.marked) == (
            STALE,
            "PL-3 moved to another document since you approved it",
            True,
        )

    def test_an_element_gone_is_stale(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", GONE)], [])
        item = _one(plan_links_apply(project))
        assert (item.outcome, item.reason, item.marked) == (STALE, "SWC 'Gone' is no longer in the model", False)

    def test_an_element_declared_twice_is_stale(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        model = Path(project.resolved_model_root)
        copy = model / "swc" / "other" / "Valve.yaml"
        copy.parent.mkdir()
        copy.write_bytes((model / "swc" / "app" / "Valve.yaml").read_bytes())
        item = _one(plan_links_apply(project))
        assert (item.outcome, item.reason, item.marked) == (STALE, "SWC 'Valve' is declared twice", False)

    def test_an_external_stub_is_stale(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", OUTSIDE)], [])
        item = _one(plan_links_apply(project))
        assert (item.outcome, item.reason, item.marked) == (STALE, "an external stub is never linked", True)

    def test_a_link_held_at_the_requirements_version_is_already_done(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        _edit(project, "swc/app/Valve.yaml", lambda document: document.update(satisfies=["PL-3@1"]))
        item = _one(plan_links_apply(project))
        assert (item.outcome, item.reason) == (ALREADY_DONE, "already linked as PL-3@1")

    @pytest.mark.parametrize("member", ["PL-3", "PL-3@7"])
    def test_a_link_held_at_another_version_is_confirmed(self, project: SwcraftProject, member: str) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        _edit(project, "swc/app/Valve.yaml", lambda document: document.update(satisfies=[member]))
        run = run_links_apply(project, dry_run=False)
        item = _one(run.plan)
        assert (item.decision, item.outcome, item.replaced, item.member, item.reason) == (
            CONFIRM,
            PLANNED,
            member,
            "PL-3@1",
            VERSION_MOVED,
        )
        assert _satisfies(project, "swc/app/Valve.yaml") == ["PL-3@1"]
        assert _approvals(project, PLANT_FILE)[0]["applied"] is True

    def test_the_requirement_is_judged_before_its_element(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", GONE)], [])
        _edit(project, "requirements/PL-3.yaml", lambda document: document.update(title="Valve cap"))
        assert _one(plan_links_apply(project)).reason == "PL-3 changed since you approved it (same version)"

    def test_an_element_edited_since_the_approval_is_linked_anyway(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        _edit(project, "swc/app/Valve.yaml", lambda document: document.update(description="a new text"))
        assert _one(plan_links_apply(project)).outcome == PLANNED


class TestAConfirmInThePreview:
    """A link held at another version is confirmed: the preview says the version moved, never that a link is new."""

    @pytest.fixture
    def confirming(self, project: SwcraftProject) -> SwcraftProject:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        _edit(project, "swc/app/Valve.yaml", lambda document: document.update(satisfies=["PL-3@7"]))
        return project

    def test_the_text_form_and_the_summary_keep_it_apart_from_a_new_link(self, confirming: SwcraftProject) -> None:
        lines = run_links_apply(confirming, dry_run=True).report.splitlines()
        assert lines[2].startswith("Summary: 0 written, 1 confirmed, ")
        assert "Links to write:" not in lines
        section = lines[lines.index("Links to confirm:") + 1]
        assert section == f"  SWC 'Valve' satisfies 'PL-3@7' → 'PL-3@1': {VERSION_MOVED}"

    def test_the_json_form_carries_it_as_a_confirm(self, confirming: SwcraftProject) -> None:
        document = run_links_apply(confirming, dry_run=True).document
        assert (document["summary"]["written"], document["summary"]["confirmed"], document["write"]) == (0, 1, [])
        (confirm,) = document["confirm"]
        assert (confirm["from"], confirm["member"], confirm["reason"]) == ("PL-3@7", "PL-3@1", VERSION_MOVED)

    def test_the_markdown_form_carries_it_as_a_confirm(self, confirming: SwcraftProject) -> None:
        text = run_links_apply(confirming, dry_run=True, markdown=True).markdown
        assert text is not None
        assert "## Links to write" not in text and "## Links to confirm" in text
        assert f"| Valve (SWC) | PL-3 | {inline_literal(f'7 → 1: {VERSION_MOVED}')} |" in text.splitlines()


# ---------------------------------------------------------------------------
# A requirement the model already links: never a second link
# ---------------------------------------------------------------------------

#: The cycle's model links ``PL-1`` to ``Pump`` (as ``PL-1@1``, the requirement being at version 2) and ``PF-1`` to
#: port ``pFlowIn`` of ``Valve``.
PUMP_LINKED = "PL-1 is linked in the model to SWC 'Pump'"
UNMARKED = "left as it is, checked again by the next Apply"


def _link_runnable(project: SwcraftProject, member: str) -> None:
    """Add *member* to the ``satisfies`` of runnable ``Run_Pump``."""
    _edit(project, "swc/app/Pump.yaml", lambda document: document["runnables"][0].update(satisfies=[member]))


class TestARequirementLinkedToAnotherElement:
    def test_the_approval_is_stale_unmarked_and_unwritten_and_the_others_are_written(
        self, project: SwcraftProject
    ) -> None:
        write_store(project, PLANT, [approval(project, "PL-1", VALVE), approval(project, "PL-3", VALVE)], [])
        run = run_links_apply(project, dry_run=False)
        stale, written = run.plan.items
        assert (stale.requirement, stale.outcome, stale.reason, stale.marked) == ("PL-1", STALE, PUMP_LINKED, False)
        assert (written.requirement, written.outcome) == ("PL-3", PLANNED)
        assert _satisfies(project, "swc/app/Valve.yaml") == ["PL-3@1"]
        assert _satisfies(project, "swc/app/Pump.yaml") == ["PL-1@1"]
        assert [(entry.get("applied"), entry.get("stale")) for entry in _approvals(project, PLANT_FILE)] == [
            (None, None),
            (True, None),
        ]

    @pytest.mark.parametrize(
        ("identifier", "target", "linking", "reason"),
        [
            ("PF-1", TASK, None, "PF-1 is linked in the model to port 'pFlowIn' of SWC 'Valve'"),
            ("PL-3", VALVE, "runnable", "PL-3 is linked in the model to runnable 'Run_Pump' of SWC 'Pump'"),
            ("PL-3", VALVE, "stub", "PL-3 is linked in the model to SWC 'Outside'"),
            (
                "PL-1",
                VALVE,
                "runnable",
                "PL-1 is linked in the model to SWC 'Pump' and runnable 'Run_Pump' of SWC 'Pump'",
            ),
        ],
        ids=["a port", "a runnable", "an external stub", "two elements"],
    )
    def test_the_linked_elements_are_the_link_views(
        self, project: SwcraftProject, identifier: str, target: dict[str, Any], linking: str | None, reason: str
    ) -> None:
        if linking == "runnable":
            _link_runnable(project, f"{identifier}@1")
        if linking == "stub":
            _edit(project, "swc/app/Outside.yaml", lambda document: document.update(satisfies=["PL-3"]))
        write_store(
            project, PLATFORM if identifier.startswith("PF") else PLANT, [approval(project, identifier, target)], []
        )
        item = _one(plan_links_apply(project))
        assert (item.outcome, item.reason, item.marked) == (STALE, reason, False)

    def test_the_approval_is_written_once_the_other_link_is_gone(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        _link_runnable(project, "PL-3@1")
        assert run_links_apply(project, dry_run=False).written == ()
        _link_runnable(project, "PL-2@1")
        assert run_links_apply(project, dry_run=False).written == ("model/swc/app/Valve.yaml", PLANT_FILE)
        assert _satisfies(project, "swc/app/Valve.yaml") == ["PL-3@1"]

    @pytest.mark.parametrize(
        ("valve", "outcome", "decision", "reason"),
        [
            ("PL-3@1", ALREADY_DONE, ACCEPT, "already linked as PL-3@1"),
            ("PL-3", PLANNED, CONFIRM, VERSION_MOVED),
        ],
        ids=["at the requirement's version", "at an older version"],
    )
    @pytest.mark.parametrize("runnable", [None, "PL-3@1"], ids=["alone", "beside another element"])
    def test_the_approved_element_linked_is_already_done_or_a_confirm(
        self, project: SwcraftProject, valve: str, outcome: str, decision: str, reason: str, runnable: str | None
    ) -> None:
        if runnable is not None:
            _link_runnable(project, runnable)
        _edit(project, "swc/app/Valve.yaml", lambda document: document.update(satisfies=[valve]))
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        item = _one(run_links_apply(project, dry_run=False).plan)
        assert (item.outcome, item.decision, item.reason) == (outcome, decision, reason)
        assert _satisfies(project, "swc/app/Valve.yaml") == ["PL-3@1"]
        pump = load_yaml_document(
            (Path(project.resolved_model_root) / PUMP_FILE.removeprefix("model/")).read_text(encoding="utf-8")
        )
        assert pump["runnables"][0].get("satisfies") == (None if runnable is None else [runnable])
        assert _approvals(project, PLANT_FILE)[0]["applied"] is True

    def test_the_three_report_forms_name_the_linked_element(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write_store(project, PLANT, [approval(project, "PL-1", VALVE)], [])
        report = _root(project).parent / "report.md"
        argv = ["links", "apply", "--report", str(report), "--project", _manifest(project)]
        before = tree(_root(project))
        code, out, err = run_swcraft(argv, monkeypatch, capsys)
        assert (code, err) == (0, "")
        lines = out.splitlines()
        assert lines[1] == (
            "Summary: 0 written, 0 confirmed, 0 rejected, 0 already done, 1 stale, 0 not written, 0 undecided; 0 files"
        )
        assert lines[lines.index("Stale:") + 1] == f"  PL-1 on SWC 'Valve': {PUMP_LINKED}; {UNMARKED}"
        assert f"| Valve (SWC) | PL-1 | {inline_literal(f'{PUMP_LINKED}; {UNMARKED}')} |" in (
            report.read_text(encoding="utf-8").splitlines()
        )
        assert tree(_root(project)) == before
        code, out, err = run_swcraft([*argv[:2], "--format", "json", *argv[4:]], monkeypatch, capsys)
        assert (code, err) == (0, "")
        document = json.loads(out)
        assert (document["summary"]["stale"], document["write"]) == (1, [])
        assert document["stale"] == [
            {"requirement": "PL-1", "version": 2, "target": VALVE, "reason": PUMP_LINKED},
        ]
        assert tree(_root(project)) == before


class TestALinkThatArrivesBeforeTheWrite:
    def test_one_after_the_dry_run_moves_the_digest_and_the_write_then_leaves_the_approval(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        code, out, _ = run_swcraft(
            ["links", "apply", "--dry-run", "--project", _manifest(project)], monkeypatch, capsys
        )
        assert code == 0 and "  SWC 'Valve' satisfies 'PL-3@1'" in out.splitlines()
        (digest,) = [line.removeprefix("Plan: ") for line in out.splitlines() if line.startswith("Plan: ")]
        _link_runnable(project, "PL-3@1")  # git brings the link to another element
        before = tree(_root(project))
        argv = ["links", "apply", "--expect-plan", digest, "--project", _manifest(project)]
        code, out, err = run_swcraft(argv, monkeypatch, capsys)
        assert (code, out) == (1, "")
        assert err == "Error: the plan changed since the dry run; run the dry run again\n"
        assert tree(_root(project)) == before
        code, out, err = run_swcraft(["links", "apply", "--project", _manifest(project)], monkeypatch, capsys)
        assert (code, err) == (0, "")
        reason = "PL-3 is linked in the model to runnable 'Run_Pump' of SWC 'Pump'"
        assert f"  PL-3 on SWC 'Valve': {reason}; {UNMARKED}" in out.splitlines()
        assert tree(_root(project)) == before

    def test_one_after_the_plan_refuses_the_staged_write(self, project: SwcraftProject) -> None:
        """The file that gained the link was read by the re-check alone, never planned, and is compared anyway."""
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        plan = plan_links_apply(project)
        assert [planned.target for planned in plan.model_files] == ["model/swc/app/Valve.yaml"]
        _link_runnable(project, "PL-3@1")
        before = tree(_root(project))
        with pytest.raises(TraceApplyError, match=f"the file {re.escape(PUMP_FILE)} changed while Apply ran"):
            trace_apply.apply_plan(plan)
        assert tree(_root(project)) == before


# ---------------------------------------------------------------------------
# A requirement of several links: a model link blocks only when it is not the requirement's own
# ---------------------------------------------------------------------------

PL3_ON_PUMP = "PL-3 is linked in the model to SWC 'Pump'"


def _groups(project: SwcraftProject, *targets: dict[str, Any]) -> list[dict[str, Any]]:
    """``PL-3``'s proposals, one group per element of *targets*."""
    return [proposal(project, "PL-3", group={"target": target, "reason": "r"}) for target in targets]


def _link_pump(project: SwcraftProject) -> None:
    """Add ``PL-3@1`` to ``Pump``'s own ``satisfies``, as a link that came through git."""
    _edit(project, "swc/app/Pump.yaml", lambda document: document["satisfies"].append("PL-3@1"))


def _rewrite_approvals(project: SwcraftProject, approvals: list[dict[str, Any]]) -> None:
    """Replace Plant's approvals file by *approvals*, through the store's writer, as a hand edit would."""
    current = (_root(project) / PLANT_FILE).read_bytes()
    write_approvals(project, approvals_file(PLANT, approvals), current)


class TestASecondLinkOfARequirement:
    def test_a_git_link_the_ai_also_named_lets_the_other_approval_be_written(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], _groups(project, PUMP, VALVE))
        _link_pump(project)
        run = run_links_apply(project, dry_run=False)
        assert (_one(run.plan).outcome, _one(run.plan).marked) == (PLANNED, True)
        assert _satisfies(project, "swc/app/Valve.yaml") == ["PL-3@1"]
        assert _satisfies(project, "swc/app/Pump.yaml") == ["PL-1@1", "PL-3@1"]

    def test_a_git_link_named_by_nobody_is_stale_and_unmarked(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], _groups(project, PUMP, VALVE))
        _link_runnable(project, "PL-3@1")
        item = _one(plan_links_apply(project))
        reason = "PL-3 is linked in the model to runnable 'Run_Pump' of SWC 'Pump'"
        assert (item.outcome, item.reason, item.marked) == (STALE, reason, False)

    def test_a_git_link_the_ai_named_alone_is_stale_and_unmarked(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], _groups(project, PUMP))
        _link_pump(project)
        item = _one(plan_links_apply(project))
        assert (item.outcome, item.reason, item.marked) == (STALE, PL3_ON_PUMP, False)

    def test_a_persons_pick_of_an_element_the_ai_did_not_name_beside_a_git_link_is_stale(
        self, project: SwcraftProject
    ) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", TASK)], _groups(project, PUMP, VALVE))
        _link_pump(project)
        item = _one(plan_links_apply(project))
        assert (item.outcome, item.reason, item.marked) == (STALE, PL3_ON_PUMP, False)

    def test_both_links_approved_and_applied_one_after_the_other(self, project: SwcraftProject) -> None:
        proposals = _groups(project, PUMP, VALVE)
        write_store(project, PLANT, [{**approval(project, "PL-3", PUMP), "proposedBy": "ai"}], proposals)
        assert run_links_apply(project, dry_run=False).written == (PUMP_FILE, PLANT_FILE)
        (first,) = _approvals(project, PLANT_FILE)
        _rewrite_approvals(project, [first, {**approval(project, "PL-3", VALVE), "proposedBy": "ai"}])
        run = run_links_apply(project, dry_run=False)
        assert [(item.target.name, item.outcome, item.reason) for item in run.plan.items] == [
            ("Pump", ALREADY_DONE, APPLIED_EARLIER),
            ("Valve", PLANNED, None),
        ]
        assert run.written == ("model/swc/app/Valve.yaml", PLANT_FILE)
        assert _satisfies(project, "swc/app/Pump.yaml") == ["PL-1@1", "PL-3@1"]
        assert _satisfies(project, "swc/app/Valve.yaml") == ["PL-3@1"]

    def test_a_moved_link_that_arrives_through_git_keeps_its_requirement_stale(self, project: SwcraftProject) -> None:
        moved = {**approval(project, "PL-3", TASK), "instead": VALVE}
        kept = {**approval(project, "PL-3", PUMP), "proposedBy": "ai"}
        write_store(project, PLANT, [moved, kept], _groups(project, PUMP, VALVE))
        _edit(project, "swc/app/Valve.yaml", lambda document: document.update(satisfies=["PL-3@1"]))
        before = tree(_root(project))
        run = run_links_apply(project, dry_run=False)
        reason = "PL-3 is linked in the model to SWC 'Valve'"
        assert [(item.target.name, item.outcome, item.reason, item.marked) for item in run.plan.items] == [
            ("Pump", STALE, reason, False),
            ("Task10ms", STALE, reason, False),
        ]
        assert run.written == () and tree(_root(project)) == before

    def test_a_link_apply_wrote_and_a_hand_moved_approval_keep_the_move_stale(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], _groups(project, PUMP, VALVE))
        assert "model/swc/app/Valve.yaml" in run_links_apply(project, dry_run=False).written
        _rewrite_approvals(project, [{**approval(project, "PL-3", TASK), "instead": VALVE}])
        item = _one(run_links_apply(project, dry_run=False).plan)
        assert (item.outcome, item.reason, item.marked) == (STALE, "PL-3 is linked in the model to SWC 'Valve'", False)
        assert _satisfies(project, "tasks/Task10ms.yaml") == ["PF-2@1"]

    def test_a_changed_requirement_confirms_each_link_on_its_own(self, project: SwcraftProject) -> None:
        both = [{**approval(project, "PL-3", target), "proposedBy": "ai"} for target in (PUMP, VALVE)]
        write_store(project, PLANT, both, _groups(project, PUMP, VALVE))
        run_links_apply(project, dry_run=False)
        _edit(project, "requirements/PL-3.yaml", lambda document: document.update(version=2, title="Valve cap"))
        applied_valve = _approvals(project, PLANT_FILE)[1]
        _rewrite_approvals(project, [{**approval(project, "PL-3", PUMP), "proposedBy": "ai"}, applied_valve])
        run = run_links_apply(project, dry_run=False)
        assert [(item.target.name, item.decision, item.outcome, item.reason) for item in run.plan.items] == [
            ("Pump", CONFIRM, PLANNED, VERSION_MOVED),
            ("Valve", ACCEPT, ALREADY_DONE, APPLIED_EARLIER),
        ]
        assert _satisfies(project, "swc/app/Pump.yaml") == ["PL-1@1", "PL-3@2"]
        assert _satisfies(project, "swc/app/Valve.yaml") == ["PL-3@1"]

    def test_a_proposals_file_apply_cannot_read_names_no_proposal(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], _groups(project, PUMP, VALVE))
        _link_pump(project)
        (store_directory(project) / f"{document_stem(PLANT)}{PROPOSALS_SUFFIX}").write_bytes(b"{not json")
        item = _one(plan_links_apply(project))
        assert (item.outcome, item.reason, item.marked) == (STALE, PL3_ON_PUMP, False)

    def test_the_proposals_file_is_not_compared_at_the_renames(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], _groups(project, PUMP, VALVE))
        _link_pump(project)
        plan = plan_links_apply(project)
        proposals = store_directory(project) / f"{document_stem(PLANT)}{PROPOSALS_SUFFIX}"
        proposals.write_bytes(proposals.read_bytes() + b" ")
        assert trace_apply.apply_plan(plan) == ["model/swc/app/Valve.yaml", PLANT_FILE]


# ---------------------------------------------------------------------------
# What an approval's marks and its target make of it
# ---------------------------------------------------------------------------


class TestTheMarks:
    def test_an_approval_of_no_element_writes_nothing_and_counts_nowhere(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", None)], [])
        before = tree(_root(project))
        run = run_links_apply(project, dry_run=False)
        assert run.plan.items == ()
        assert run.report.splitlines()[1] == (
            "Summary: 0 written, 0 confirmed, 0 rejected, 0 already done, 0 stale, 0 not written, 0 undecided; 0 files"
        )
        assert run.written == ()
        assert tree(_root(project)) == before

    def test_a_stale_mark_is_terminal(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE, stale="was stale")], [])
        assert plan_links_apply(project).items == ()

    def test_an_applied_mark_whose_link_the_model_holds_is_already_done_and_not_rewritten(
        self, project: SwcraftProject
    ) -> None:
        write_store(project, PLANT, [approval(project, "PL-1", PUMP, applied=True)], [])
        plan = plan_links_apply(project)
        assert (_one(plan).outcome, _one(plan).reason) == (ALREADY_DONE, APPLIED_EARLIER)
        assert plan.changes_nothing and plan.files() == ()

    def test_an_applied_mark_whose_link_the_model_does_not_hold_is_pending_again(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE, applied=True)], [])
        run = run_links_apply(project, dry_run=False)
        assert _one(run.plan).outcome == PLANNED
        assert run.written == ("model/swc/app/Valve.yaml",)  # the mark already says applied: the file stays
        assert _satisfies(project, "swc/app/Valve.yaml") == ["PL-3@1"]

    def test_an_applied_mark_that_no_longer_holds_becomes_stale(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", OUTSIDE, applied=True)], [])
        run = run_links_apply(project, dry_run=False)
        assert not run.plan.changes_nothing, "a mark alone is a change"
        assert "No change." not in run.report.splitlines()
        assert run.written == (PLANT_FILE,)
        (marked,) = _approvals(project, PLANT_FILE)
        assert marked["stale"] == "an external stub is never linked" and "applied" not in marked

    def test_an_applied_mark_of_a_composition_stays_with_its_link_and_is_stale_once_the_link_is_gone(
        self, project: SwcraftProject
    ) -> None:
        """Nothing is linked to a composition: the model's own link stays, and once it is gone none is written."""
        (composition,) = (Path(project.resolved_model_root) / "compositions").rglob("Plant.yaml")
        text = composition.read_text(encoding="utf-8")
        composition.write_text(text + "satisfies:\n- PL-2@1\n", encoding="utf-8", newline="\n")
        write_store(project, PLANT, [approval(project, "PL-2", PLANT_COMPOSITION, applied=True)], [])
        before = tree(_root(project))
        run = run_links_apply(project, dry_run=False)
        assert (_one(run.plan).outcome, _one(run.plan).reason) == (ALREADY_DONE, APPLIED_EARLIER)
        assert run.written == () and tree(_root(project)) == before
        composition.write_text(text, encoding="utf-8", newline="\n")
        model = tree(Path(project.resolved_model_root))
        run = run_links_apply(project, dry_run=False)
        assert (_one(run.plan).outcome, _one(run.plan).reason) == (STALE, NEVER_LINKED)
        assert run.written == (PLANT_FILE,) and tree(Path(project.resolved_model_root)) == model
        (marked,) = _approvals(project, PLANT_FILE)
        assert marked["stale"] == NEVER_LINKED and "applied" not in marked

    def test_a_cause_that_may_pass_is_reported_and_never_marked(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", GONE), approval(project, "PL-4", VALVE)], [])
        model = Path(project.resolved_model_root)
        copy = model / "swc" / "other" / "Valve.yaml"
        copy.parent.mkdir()
        copy.write_bytes((model / "swc" / "app" / "Valve.yaml").read_bytes())
        before = tree(_root(project))
        run = run_links_apply(project, dry_run=False)
        assert [item.outcome for item in run.plan.items] == [STALE, STALE]
        assert run.plan.changes_nothing and run.written == ()
        assert (
            "  PL-4 on SWC 'Valve': SWC 'Valve' is declared twice; left as it is, checked again by the next Apply"
            in (run.report.splitlines())
        )
        assert tree(_root(project)) == before
        copy.unlink()  # the duplicate pasted mid-edit is gone: the next Apply writes the approval
        second = run_links_apply(project, dry_run=False)
        assert [(item.requirement, item.outcome) for item in second.plan.items] == [("PL-3", STALE), ("PL-4", PLANNED)]
        assert [entry.get("applied") for entry in _approvals(project, PLANT_FILE)] == [None, True]

    def test_an_applied_run_marks_every_approval_it_decided(self, project: SwcraftProject) -> None:
        write_store(
            project,
            PLANT,
            [approval(project, "PL-1", PUMP), approval(project, "PL-2", P_FLOW), approval(project, "PL-3", None)],
            [],
        )
        write_store(project, PLATFORM, [approval(project, "PF-3", TASK), approval(project, "PF-4", GONE)], [])
        run = run_links_apply(project, dry_run=False)
        assert run.written == (
            "model/swc/app/Pump.yaml",
            "model/tasks/Task10ms.yaml",
            PLANT_FILE,
            PLATFORM_FILE,
        )
        assert [entry.get("applied") for entry in _approvals(project, PLANT_FILE)] == [True, True, None]
        assert [(entry.get("applied"), entry.get("stale")) for entry in _approvals(project, PLATFORM_FILE)] == [
            (True, None),
            (None, None),
        ]
        assert sorted(path.name for path in store_directory(project).iterdir() if path.name.startswith(".")) == [
            ".gitignore"
        ]
        second = run_links_apply(project, dry_run=False)
        assert second.written == () and second.plan.changes_nothing

    def test_a_dry_run_writes_nothing(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        before = tree(_root(project))
        run = run_links_apply(project, dry_run=True)
        assert run.written == () and len(run.plan.writes) == 1
        assert tree(_root(project)) == before


# ---------------------------------------------------------------------------
# One plan over the whole store
# ---------------------------------------------------------------------------


class TestOnePlan:
    def test_two_documents_are_one_plan_with_one_digest(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        write_store(project, PLATFORM, [approval(project, "PF-3", TASK)], [])
        plan = plan_links_apply(project)
        assert [(item.file, item.requirement) for item in plan.items] == [(PLANT_FILE, "PL-3"), (PLATFORM_FILE, "PF-3")]
        assert [planned.target for planned in plan.store_files] == [PLANT_FILE, PLATFORM_FILE]
        assert plan.digest == plan_links_apply(project).digest
        assert run_links_apply(project, dry_run=True).document["plan"] == plan.digest

    def test_a_changed_second_file_refuses_the_whole_run(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        write_store(project, PLATFORM, [approval(project, "PF-3", TASK)], [])
        plan = plan_links_apply(project)
        second = _root(project) / PLATFORM_FILE
        second.write_bytes(second.read_bytes() + b" ")
        before = tree(_root(project))
        with pytest.raises(TraceApplyError, match=f"the file {re.escape(PLATFORM_FILE)} changed while Apply ran"):
            trace_apply.apply_plan(plan)
        assert tree(_root(project)) == before

    def test_a_changed_file_the_run_only_read_refuses_the_whole_run(self, project: SwcraftProject) -> None:
        """An approvals file whose marks do not move is not rewritten, yet its bytes are compared before any rename."""
        write_store(project, PLANT, [approval(project, "PL-1", PUMP, applied=True)], [])
        write_store(project, PLATFORM, [approval(project, "PF-3", TASK)], [])
        plan = plan_links_apply(project)
        assert PLANT_FILE not in [planned.target for planned in plan.store_files]
        first = _root(project) / PLANT_FILE
        first.write_bytes(first.read_bytes() + b" ")
        before = tree(_root(project))
        with pytest.raises(TraceApplyError, match=f"the file {re.escape(PLANT_FILE)} changed while Apply ran"):
            trace_apply.apply_plan(plan)
        assert tree(_root(project)) == before

    def test_an_absent_store_plans_nothing(self, project: SwcraftProject) -> None:
        run = run_links_apply(project, dry_run=True)
        assert run.plan.changes_nothing and "No change." in run.report.splitlines()

    def test_the_summary_line_keeps_its_seven_counts(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE), approval(project, "PL-4", GONE)], [])
        lines = run_links_apply(project, dry_run=True).report.splitlines()
        assert lines[:2] == ["Write links to the model", "Dry run: nothing was written."]
        assert SUMMARY.match(lines[2]), lines[2]
        assert lines[3].startswith("Plan: sha256:")
        assert (
            "  PL-4 on SWC 'Gone': SWC 'Gone' is no longer in the model; left as it is, checked again by the next Apply"
            in lines
        )


# ---------------------------------------------------------------------------
# The refusals
# ---------------------------------------------------------------------------


class TestTheRefusals:
    def test_an_unreadable_approvals_file_is_refused_naming_it(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        (_root(project) / PLANT_FILE).write_bytes(b"[]")
        with pytest.raises(StoreFileError) as caught:
            plan_links_apply(project)
        assert caught.value.file == PLANT_FILE

    def test_two_documents_of_one_stem_are_refused_naming_both(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        first, second = COLLIDING_DOCUMENTS
        needs = [cycle_need("PL-1", document=first), cycle_need("PL-2", document=second)]
        project = imported_project(tmp_path / "project", monkeypatch, capsys, needs)
        with pytest.raises(StemCollisionError) as caught:
            plan_links_apply(project)
        assert caught.value.documents == (first, second)

    def test_a_held_lock_refuses_the_write_and_leaves_every_byte(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        (store_directory(project) / lock_name(document_stem(PLANT))).write_bytes(b"")
        before = tree(_root(project))
        with pytest.raises(StoreWriteRefusal) as caught:
            run_links_apply(project, dry_run=False)
        assert caught.value.file == PLANT_FILE and "under way" in caught.value.sentence
        assert tree(_root(project)) == before

    def test_a_held_proposals_lock_does_not_refuse_the_write(self, project: SwcraftProject) -> None:
        """An agent's hand-in holds the proposals file's own lock, never the one Apply and the tab take."""
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        lock = store_directory(project) / lock_name(document_stem(PLANT), PROPOSALS_SUFFIX)
        lock.write_bytes(b"")
        run_links_apply(project, dry_run=False)
        assert _satisfies(project, "swc/app/Valve.yaml") == ["PL-3@1"]
        assert lock.is_file(), "another writer's lock stays"

    def test_a_later_held_lock_frees_every_lock_taken_before_it(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        write_store(project, PLATFORM, [approval(project, "PF-3", TASK)], [])
        (store_directory(project) / lock_name(document_stem(PLATFORM))).write_bytes(b"")
        before = tree(_root(project))
        with pytest.raises(StoreWriteRefusal) as caught:
            run_links_apply(project, dry_run=False)
        assert caught.value.file == PLATFORM_FILE
        assert tree(_root(project)) == before
        assert not (store_directory(project) / lock_name(document_stem(PLANT))).exists()

    def test_an_approvals_file_that_cannot_be_read_is_refused_naming_it(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        unreadable = _root(project) / PLANT_FILE
        unreadable.unlink()
        unreadable.mkdir()
        code, out, err = run_swcraft(["links", "apply", "--project", _manifest(project)], monkeypatch, capsys)
        assert (code, out) == (1, "")
        assert err.startswith(f"Error: {PLANT_FILE}: (top level): cannot be read (") and str(_root(project)) not in err

    def test_an_apply_puts_a_deleted_gitignore_back(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        ignore = store_directory(project) / ".gitignore"
        ignore.unlink()
        run_links_apply(project, dry_run=False)
        assert ignore.read_bytes() == b"*\n"

    def test_an_approvals_file_no_mark_moves_is_not_rewritten_whatever_its_form(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-1", PUMP, applied=True)], [])
        hand_formatted = _root(project) / PLANT_FILE
        hand_formatted.write_bytes(json.dumps(json.loads(hand_formatted.read_bytes())).encode("utf-8"))
        before = tree(_root(project))
        run = run_links_apply(project, dry_run=False)
        assert run.plan.changes_nothing and "No change." in run.report.splitlines()
        assert tree(_root(project)) == before

    def test_a_dead_lock_is_taken_over_and_the_links_are_written(self, project: SwcraftProject) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        lock = store_directory(project) / lock_name(document_stem(PLANT))
        _age_past_dead(lock)
        run_links_apply(project, dry_run=False)
        assert _satisfies(project, "swc/app/Valve.yaml") == ["PL-3@1"]
        assert _approvals(project, PLANT_FILE)[0]["applied"] is True
        assert not lock.exists()

    def test_the_rollback_at_a_failing_rename_leaves_every_file_at_its_prior_bytes(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        before = tree(_root(project))
        calls = failing_replace(monkeypatch, 2)
        with pytest.raises(OSError, match="injected rename failure"):
            run_links_apply(project, dry_run=False)
        assert Path(calls[-1]).name == Path(PLANT_FILE).name
        assert tree(_root(project)) == before
        assert not [path for path in _root(project).rglob("*") if path.name.endswith(".tmp")]


# ---------------------------------------------------------------------------
# Through the command line
# ---------------------------------------------------------------------------


class TestTheCommand:
    def test_the_dry_runs_digest_lets_the_write_run_and_a_moved_plan_is_refused(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        code, out, err = run_swcraft(
            ["links", "apply", "--dry-run", "--project", _manifest(project)], monkeypatch, capsys
        )
        assert (code, err) == (0, "")
        (digest,) = [line.removeprefix("Plan: ") for line in out.splitlines() if line.startswith("Plan: ")]
        _edit(project, "swc/app/Valve.yaml", lambda document: document.update(description="moved"))
        before = tree(_root(project))
        argv = ["links", "apply", "--expect-plan", digest, "--project", _manifest(project)]
        code, out, err = run_swcraft(argv, monkeypatch, capsys)
        assert (code, out) == (1, "")
        assert err == "Error: the plan changed since the dry run; run the dry run again\n"
        assert tree(_root(project)) == before
        code, out, err = run_swcraft(
            ["links", "apply", "--dry-run", "--project", _manifest(project)], monkeypatch, capsys
        )
        (digest,) = [line.removeprefix("Plan: ") for line in out.splitlines() if line.startswith("Plan: ")]
        argv = ["links", "apply", "--expect-plan", digest, "--project", _manifest(project)]
        assert run_swcraft(argv, monkeypatch, capsys)[0] == 0
        assert _satisfies(project, "swc/app/Valve.yaml") == ["PL-3@1"]

    def test_the_json_form_is_the_report_document(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        argv = ["links", "apply", "--dry-run", "--format", "json", "--project", _manifest(project)]
        code, out, err = run_swcraft(argv, monkeypatch, capsys)
        assert (code, err) == (0, "")
        assert json.loads(out) == run_links_apply(project, dry_run=True).document
        assert json.loads(out)["kind"] == "link-apply"

    def test_an_absent_store_is_no_change_and_exit_0(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code, out, err = run_swcraft(
            ["links", "apply", "--dry-run", "--project", _manifest(project)], monkeypatch, capsys
        )
        assert (code, err) == (0, "")
        assert "No change." in out.splitlines()

    def test_an_unreadable_approvals_file_is_an_error_line_naming_it(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        (_root(project) / PLANT_FILE).write_bytes(b"{")
        code, out, err = run_swcraft(
            ["links", "apply", "--dry-run", "--project", _manifest(project)], monkeypatch, capsys
        )
        assert (code, out) == (1, "")
        assert err.startswith(f"Error: {PLANT_FILE}: ") and str(_root(project)) not in err

    def test_a_pin_mismatch_refuses_the_apply(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        manifest = Path(_manifest(project))
        document = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        document["toolchain_version"] = "9.9.9"
        manifest.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")
        code, out, err = run_swcraft(["links", "apply", "--dry-run", "--project", str(manifest)], monkeypatch, capsys)
        assert (code, out) == (1, "")
        assert_the_pin_refusal(err, "links")

    def test_a_failed_write_prints_what_the_rollback_could_not_restore_after_the_error_line(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        failing_replace(monkeypatch, 2)

        def refuse(path: Path, data: bytes) -> int:
            raise OSError("injected restore failure")

        monkeypatch.setattr(Path, "write_bytes", refuse)
        code, out, err = run_swcraft(["links", "apply", "--project", _manifest(project)], monkeypatch, capsys)
        assert (code, out) == (1, "")
        assert err.splitlines() == [
            "Error: injected rename failure",
            "the rollback could not restore: model/swc/app/Valve.yaml",
        ]

    def test_a_report_of_another_suffix_is_what_was_printed(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
        report = _root(project).parent / "report.txt"
        argv = ["links", "apply", "--dry-run", "--report", str(report), "--project", _manifest(project)]
        code, out, _ = run_swcraft(argv, monkeypatch, capsys)
        assert code == 0
        assert report.read_text(encoding="utf-8") == out

    def test_the_markdown_report_carries_the_new_words(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write_store(project, PLANT, [approval(project, "PL-3", VALVE), approval(project, "PL-4", OUTSIDE)], [])
        report = _root(project).parent / "report.md"
        argv = ["links", "apply", "--dry-run", "--report", str(report), "--project", _manifest(project)]
        assert run_swcraft(argv, monkeypatch, capsys)[0] == 0
        text = report.read_text(encoding="utf-8")
        assert text.startswith("# Write links to the model\n")
        assert "approve it again" in text and "search" not in text.lower()


# ---------------------------------------------------------------------------
# A killed run
# ---------------------------------------------------------------------------

#: A child that runs ``swcraft links apply`` and dies at its *N*-th rename, as a killed process would.
_KILLED_AT_A_RENAME = (
    "import os, sys\n"
    "from swcraft_tools.cli import main\n"
    "real, count, dying = os.replace, [0], int(sys.argv[1])\n"
    "def replace(src, dst):\n"
    "    count[0] += 1\n"
    "    if count[0] == dying:\n"
    "        os._exit(9)\n"
    "    real(src, dst)\n"
    "os.replace = replace\n"
    "sys.argv = ['swcraft', 'links', 'apply', '--project', sys.argv[2]]\n"
    "main()\n"
)


def test_a_killed_run_converges_once_its_locks_are_dead(
    project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_store(project, PLANT, [approval(project, "PL-3", VALVE)], [])
    killed = subprocess.run(
        [sys.executable, "-c", _KILLED_AT_A_RENAME, "2", _manifest(project)], capture_output=True, timeout=300
    )
    assert killed.returncode == 9, killed.stderr
    assert _satisfies(project, "swc/app/Valve.yaml") == ["PL-3@1"]  # the model file's rename got through
    assert "applied" not in _approvals(project, PLANT_FILE)[0]
    lock = store_directory(project) / lock_name(document_stem(PLANT))
    assert lock.exists()

    code, _, err = run_swcraft(["links", "apply", "--project", _manifest(project)], monkeypatch, capsys)
    assert code == 1 and "another write of this document is under way" in err
    _age_past_dead(lock)  # ten minutes on, nobody deleting anything
    code, out, _ = run_swcraft(["links", "apply", "--project", _manifest(project)], monkeypatch, capsys)
    assert code == 0
    assert "  PL-3 on SWC 'Valve': already linked as PL-3@1" in out.splitlines()
    assert _approvals(project, PLANT_FILE)[0]["applied"] is True
    assert _satisfies(project, "swc/app/Valve.yaml") == ["PL-3@1"]
    left = [path for path in _root(project).rglob("*") if path.name.endswith(".tmp")]
    assert left and all(path.parent == store_directory(project) for path in left)  # the killed run's, git-ignored
