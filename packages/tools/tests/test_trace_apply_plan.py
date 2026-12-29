"""Apply's plan and its report: the planned texts, the raised levels, the digest and the report forms.

Nothing here writes: :func:`~swcraft_tools.trace_apply.plan_links_apply` decides, and the staged write is
``test_trace_apply_write.py``'s. The approvals' own re-check is ``test_requirement_links_apply.py``'s; these cases
hold what Apply does with an item once it is planned, whatever its source. Every model is synthetic
(``trace_models``), written in the writer's own form first unless a test is about a file that is not, and every
approvals file is built by ``ApplyProject.approve``.
"""

from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import Any

import pytest
from swcraft_tools.link_identity import NEVER_LINKED
from swcraft_tools.trace_address import TargetAddress
from swcraft_tools.trace_apply import (
    NOT_WRITTEN,
    PLANNED,
    STALE,
    ApplyPlan,
    TraceApplyError,
    render_report,
    report_document,
)
from swcraft_tools.yaml_load import load_yaml_document
from trace_models import (
    CTL,
    OUT,
    STEP,
    TOP,
    ApplyProject,
    TraceModel,
    apply_model,
    port,
    runnable,
    tree,
    writer_form,
)


def _one(plan: ApplyPlan) -> Any:
    assert len(plan.items) == 1, plan.items
    return plan.items[0]


def _text(plan: ApplyPlan, target: str) -> str:
    return next(planned.text for planned in plan.model_files if planned.target == target)


@pytest.fixture
def project(tmp_path: Path) -> ApplyProject:
    return ApplyProject(tmp_path, apply_model())


# ---------------------------------------------------------------------------
# The target as the re-check finds it
# ---------------------------------------------------------------------------


def test_an_element_form_member_is_no_link_of_the_requirement(project: ApplyProject) -> None:
    project.edit("hardware/Top.yaml", lambda d: d.update(satisfies=["swc:SR-2"]))
    assert _one(project.plan(project.approve({"SR-2": TOP}))).outcome == PLANNED


class TestHardwareKinds:
    """All four hardware kinds share one layer: a target of the wrong kind is no element of the model."""

    @pytest.fixture
    def every_kind(self, tmp_path: Path) -> ApplyProject:
        return ApplyProject(tmp_path, _every_kind())

    def test_a_core_named_as_a_processor_is_stale(self, every_kind: ApplyProject) -> None:
        item = _one(every_kind.plan(every_kind.approve({"R-1": TargetAddress("processor", None, "Core0")})))
        assert (item.outcome, item.reason) == (STALE, "Processor 'Core0' is no longer in the model")

    def test_the_right_kind_is_planned(self, every_kind: ApplyProject) -> None:
        core = TargetAddress("core", None, "Core0")
        assert _one(every_kind.plan(every_kind.approve({"R-1": core}))).outcome == PLANNED


@pytest.mark.parametrize(
    "target",
    [
        TargetAddress("swc", None, "Outside"),
        TargetAddress("port", "Outside", "pBus"),
        TargetAddress("interface", None, "IExt"),
    ],
    ids=["component", "port", "interface"],
)
def test_an_approval_on_an_external_stub_is_stale(tmp_path: Path, target: TargetAddress) -> None:
    model = apply_model()
    model.component("Outside", external=True, ports=[port("pBus", interface="IExt")])
    model.external_interface("IExt", data_elements=["frame"])
    project = ApplyProject(tmp_path, model)
    item = _one(project.plan(project.approve({"SR-2": target})))
    assert (item.outcome, item.reason) == (STALE, "an external stub is never linked")


# ---------------------------------------------------------------------------
# The planned texts
# ---------------------------------------------------------------------------


def _every_kind() -> TraceModel:
    model = TraceModel()
    model.sr_interface("IData", [("value", "a value")])
    model.component("Ctl", ports=[port("pOut", interface="IData")], runnables=[runnable("Step")])
    model.composition("Top")
    model.task("Cyclic", partition="AppPartition")
    model.hardware("Mcu", "processor")
    model.hardware("Core0", "core")
    model.hardware("Ram", "memory")
    model.hardware("AppPartition", "partition")
    for number in range(1, 13):
        model.requirement(f"R-{number}", f"Requirement {number}", "text")
    return model


#: The requirement :data:`_KINDS` approves for the composition.
_COMPOSITION = "R-5"
_KINDS = [
    ("R-1", TargetAddress("swc", None, "Ctl"), "swc/app/Ctl.yaml"),
    ("R-2", TargetAddress("port", "Ctl", "pOut"), "swc/app/Ctl.yaml"),
    ("R-3", TargetAddress("runnable", "Ctl", "Step"), "swc/app/Ctl.yaml"),
    ("R-4", TargetAddress("interface", None, "IData"), "interfaces/IData.yaml"),
    ("R-5", TargetAddress("composition", None, "Top"), "compositions/Top.yaml"),
    ("R-6", TargetAddress("task", None, "Cyclic"), "tasks/Cyclic.yaml"),
    ("R-7", TargetAddress("processor", None, "Mcu"), "hardware/Mcu.yaml"),
    ("R-8", TargetAddress("core", None, "Core0"), "hardware/Core0.yaml"),
    ("R-9", TargetAddress("memory", None, "Ram"), "hardware/Ram.yaml"),
    ("R-10", TargetAddress("partition", None, "AppPartition"), "hardware/AppPartition.yaml"),
]


class TestPlannedTexts:
    @pytest.fixture
    def every_kind(self, tmp_path: Path) -> ApplyProject:
        return ApplyProject(tmp_path, _every_kind())

    def test_a_link_on_each_kind_but_a_composition_is_appended_last(self, every_kind: ApplyProject) -> None:
        """The composition's approval is stale, marked, and its file is not written: nothing is linked to one."""
        for _, target, relative in _KINDS:
            key = None if target.owner is None else f"{target.kind}s"
            every_kind.edit(relative, lambda d, key=key: (d if key is None else d[key][0]).update(satisfies=["OLD-1"]))
        writer_form(every_kind.root)
        plan = every_kind.plan(every_kind.approve({rid: target for rid, target, _ in _KINDS}))
        outcomes = {item.requirement: (item.outcome, item.reason, item.marked) for item in plan.items}
        assert outcomes.pop(_COMPOSITION) == (STALE, NEVER_LINKED, True)
        assert {outcome for outcome, _reason, _marked in outcomes.values()} == {PLANNED}
        state = {planned.target: load_yaml_document(planned.text) for planned in plan.model_files}
        assert "model/compositions/Top.yaml" not in state
        for rid, target, relative in _KINDS:
            if rid == _COMPOSITION:
                continue
            element = state[f"model/{relative}"]
            holder = (
                element
                if target.owner is None
                else next(member for member in element[f"{target.kind}s"] if member["name"] == target.name)
            )
            assert holder["satisfies"][-1] == f"{rid}@1"
            assert holder["satisfies"][0] == "OLD-1"
        assert len(plan.model_files) == 7  # the component's three targets share its one file

    def test_several_links_on_one_target_are_appended_in_the_id_order(self, every_kind: ApplyProject) -> None:
        mcu = TargetAddress("processor", None, "Mcu")
        plan = every_kind.plan(every_kind.approve({rid: mcu for rid in ("R-12", "R-2", "R-11")}))
        assert load_yaml_document(_text(plan, "model/hardware/Mcu.yaml"))["satisfies"] == [
            "R-11@1",
            "R-12@1",
            "R-2@1",
        ]

    def test_the_files_are_in_the_address_order(self, every_kind: ApplyProject) -> None:
        plan = every_kind.plan(every_kind.approve({rid: target for rid, target, _ in reversed(_KINDS)}))
        assert [planned.target for planned in plan.model_files] == [
            "model/swc/app/Ctl.yaml",
            "model/interfaces/IData.yaml",
            "model/tasks/Cyclic.yaml",
            "model/hardware/AppPartition.yaml",
            "model/hardware/Core0.yaml",
            "model/hardware/Mcu.yaml",
            "model/hardware/Ram.yaml",
        ]

    def test_each_planned_text_only_adds_lines(self, every_kind: ApplyProject) -> None:
        """Every line the file held stays, in its place; only satisfies lines are added."""
        plan = every_kind.plan(every_kind.approve({rid: target for rid, target, _ in _KINDS}))
        for planned in plan.model_files:
            assert planned.prior is not None
            before, after = planned.prior.decode("utf-8").splitlines(), planned.text.splitlines()
            matcher = difflib.SequenceMatcher(a=before, b=after, autojunk=False)
            changes = [code for code in matcher.get_opcodes() if code[0] != "equal"]
            assert changes and all(tag == "insert" for tag, *_ in changes), planned.target
            added = [line for tag, _a, _b, start, end in changes for line in after[start:end]]
            assert all(line.strip().startswith(("satisfies:", "- ")) for line in added), added

    def test_a_confirm_replaces_its_member_in_place(self, project: ApplyProject) -> None:
        project.edit("swc/app/Ctl.yaml", lambda d: d.update(satisfies=["SR-3@1", "SR-1@1", "SR-2@1"]))
        writer_form(project.root)
        plan = project.plan(project.approve({"SR-1": CTL}))
        assert load_yaml_document(_text(plan, "model/swc/app/Ctl.yaml"))["satisfies"] == ["SR-3@1", "SR-1@2", "SR-2@1"]

    def test_a_confirm_removes_its_member_when_the_current_one_is_present(self, project: ApplyProject) -> None:
        project.edit("swc/app/Ctl.yaml", lambda d: d.update(satisfies=["SR-1@1", "SR-3@1", "SR-1@2"]))
        writer_form(project.root)
        plan = project.plan(project.approve({"SR-1": CTL}))
        assert load_yaml_document(_text(plan, "model/swc/app/Ctl.yaml"))["satisfies"] == ["SR-3@1", "SR-1@2"]

    def test_a_confirm_of_a_member_listed_twice_is_not_written(self, project: ApplyProject) -> None:
        """Two copies of the member: a form Apply does not edit, reported and left for a hand edit."""
        project.edit("swc/app/Ctl.yaml", lambda d: d.update(satisfies=["SR-3@1", "SR-1@1", "SR-2@1", "SR-1@1"]))
        writer_form(project.root)
        plan = project.plan(project.approve({"SR-1": CTL}))
        assert plan.model_files == () and plan.store_files == () and plan.marks == 0
        assert [item.outcome for item in plan.items] == [NOT_WRITTEN]
        assert plan.items[0].reason == (
            "the satisfies list of SWC 'Ctl' is in a form Apply does not edit ('SR-1@1' is listed more than once); "
            "replace 'SR-1@1' with 'SR-1@2' by hand"
        )
        report = render_report(plan, dry_run=True)
        assert "0 stale, 1 not written, 0 undecided" in report and "Links not written (edit by hand):\n" in report

    def test_the_file_is_the_one_that_declares_the_element(self, tmp_path: Path) -> None:
        model = apply_model()
        model.hardware("Side", "processor")
        model.requirement("SR-4", "Side", "The side processor")
        project = ApplyProject(tmp_path, model)
        (project.root / "swc" / "app" / "Ctl.yaml").rename(project.root / "swc" / "app" / "Controller.yaml")
        (project.root / "hardware" / "Side.yaml").rename(project.root / "hardware" / "Side~1.yaml")
        plan = project.plan(
            project.approve({"SR-2": OUT, "SR-3": STEP, "SR-4": TargetAddress("processor", None, "Side")})
        )
        assert [planned.target for planned in plan.model_files] == [
            "model/swc/app/Controller.yaml",
            "model/hardware/Side~1.yaml",
        ]
        component = load_yaml_document(_text(plan, "model/swc/app/Controller.yaml"))
        assert component["ports"][0]["satisfies"] == ["SR-2@1"]
        assert component["runnables"][0]["satisfies"] == ["SR-3@1"]
        assert plan.not_written == []

    def test_a_hand_formatted_file_keeps_every_byte_but_the_inserted_lines(self, tmp_path: Path) -> None:
        """Only the satisfies lines are added: every other byte of a hand-formatted file stays."""
        project = ApplyProject(tmp_path, apply_model())
        path = project.root / "hardware" / "Top.yaml"
        prior = "# the top processor\nkind: processor\nname: Top\ndescription: the top processor\n"
        path.write_text(prior, encoding="utf-8", newline="\n")
        plan = project.plan(project.approve({"SR-2": TOP}))
        assert _text(plan, "model/hardware/Top.yaml") == prior + "satisfies:\n- SR-2@1\n"
        assert "writer's form" not in render_report(plan, dry_run=True)

    def test_a_new_key_left_of_a_first_key_behind_a_mark_refuses_the_run_and_writes_nothing(
        self, tmp_path: Path
    ) -> None:
        """The one marked form that edits to no document: the read-back stands in front of the file."""
        project = ApplyProject(tmp_path, apply_model())
        path = project.root / "hardware" / "Top.yaml"
        path.write_text(
            "\n\ufeffkind: processor\n name: Top\n description: the top processor\n", encoding="utf-8", newline="\n"
        )
        project.write(project.approve({"SR-2": TOP}))
        before = tree(project.dir)
        with pytest.raises(TraceApplyError, match="would not read back as planned"):
            project.run()
        assert tree(project.dir) == before


# ---------------------------------------------------------------------------
# Allocated levels raised
# ---------------------------------------------------------------------------


def test_a_port_link_raising_a_components_allocated_level_is_reported(tmp_path: Path) -> None:
    model = apply_model()
    model.get("requirements/SR-1.yaml")["asil"] = "B"
    model.get("requirements/SR-2.yaml")["asil"] = "D"
    model.get("swc/app/Ctl.yaml")["asil"] = "C"
    project = ApplyProject(tmp_path, model)
    plan = project.plan(project.approve({"SR-2": OUT, "SR-3": TOP}))
    assert [(raised.component, raised.before, raised.after, raised.declared) for raised in plan.raised_levels] == [
        ("Ctl", "B", "D", "C")
    ]
    assert "Allocated levels raised:\n  SWC 'Ctl': allocated level B → D (it declares C)\n" in render_report(
        plan, dry_run=True
    )


def test_a_link_that_raises_no_level_is_not_reported(tmp_path: Path) -> None:
    model = apply_model()
    model.get("requirements/SR-1.yaml")["asil"] = "D"
    model.get("requirements/SR-2.yaml")["asil"] = "B"
    project = ApplyProject(tmp_path, model)
    plan = project.plan(project.approve({"SR-2": OUT}))
    assert plan.raised_levels == ()


def test_a_raised_level_of_a_component_declaring_none_names_no_declaration(tmp_path: Path) -> None:
    model = apply_model()
    model.get("requirements/SR-2.yaml")["asil"] = "C"
    project = ApplyProject(tmp_path, model)
    plan = project.plan(project.approve({"SR-2": OUT}))
    assert [(raised.before, raised.after, raised.declared) for raised in plan.raised_levels] == [("QM", "C", None)]
    assert "Allocated levels raised:\n  SWC 'Ctl': allocated level QM → C\n" in render_report(plan, dry_run=True)


# ---------------------------------------------------------------------------
# The report, the digest and the JSON form
# ---------------------------------------------------------------------------


class TestReport:
    def test_an_applied_run_prints_no_dry_run_line(self, project: ApplyProject) -> None:
        report = render_report(project.plan(project.approve({"SR-2": TOP})), dry_run=False)
        assert "Dry run" not in report

    def test_the_digest_is_stable_and_moves_with_one_approval(self, project: ApplyProject) -> None:
        approvals = project.approve({"SR-2": TOP})
        first, second = project.plan(approvals).digest, project.plan(approvals).digest
        assert first == second and first.startswith("sha256:")
        assert project.plan(project.approve({"SR-2": OUT})).digest != first

    def test_the_json_form_carries_every_section_and_no_path(self, project: ApplyProject) -> None:
        plan = project.plan(project.approve({"SR-2": OUT}))
        report = report_document(plan, dry_run=True)
        assert report["schemaVersion"] == 1 and report["kind"] == "link-apply" and report["dryRun"] is True
        assert report["plan"] == plan.digest
        assert report["summary"] == {
            "written": 1,
            "confirmed": 0,
            "rejected": 0,
            "alreadyDone": 0,
            "stale": 0,
            "notWritten": 0,
            "undecided": 0,
            "files": 1,
            "noChange": False,
        }
        assert report["write"] == [{"requirement": "SR-2", "version": 1, "target": OUT.to_json(), "member": "SR-2@1"}]
        assert set(report) == {
            "schemaVersion", "kind", "dryRun", "plan", "summary", "write", "confirm", "reject", "alreadyDone",
            "stale", "notWritten", "raisedLevels",
        }  # fmt: skip

    def test_the_json_form_lists_a_link_not_written(self, tmp_path: Path) -> None:
        project = ApplyProject(tmp_path, apply_model())
        (project.root / "hardware" / "Top.yaml").write_text(
            "kind: processor\nname: Top\nsatisfies: [\n  SR-9@1]\n", encoding="utf-8", newline="\n"
        )
        report = report_document(project.plan(project.approve({"SR-2": TOP})), dry_run=True)
        assert report["summary"]["notWritten"] == 1 and report["write"] == []
        assert report["notWritten"] == [
            {
                "requirement": "SR-2",
                "version": 1,
                "target": TOP.to_json(),
                "member": "SR-2@1",
                "reason": "the satisfies list of Processor 'Top' is in a form Apply does not edit "
                "(a flow list over several lines); add 'SR-2@1' by hand",
            }
        ]

    def test_no_storage_path_is_printed(self, tmp_path: Path) -> None:
        project = ApplyProject(tmp_path, apply_model(), in_writer_form=False)
        approvals = project.approve({"SR-2": OUT, "SR-3": STEP, "SR-1": TOP})
        project.edit("swc/app/Ctl.yaml", lambda d: d["runnables"][0].update(description="moved"))
        plan = project.plan(approvals)
        texts = [render_report(plan, dry_run=True), json.dumps(report_document(plan, dry_run=True))]
        for text in texts:
            assert str(tmp_path) not in text
            for storage in ("model/", "swc/app", ".yaml", "hardware/", "requirement-links"):
                assert storage not in text

    def test_a_control_character_is_printed_escaped(self, project: ApplyProject) -> None:
        report = render_report(
            project.plan(project.approve({"SR-2": TargetAddress("processor", None, "Gh\x1bost")})), dry_run=True
        )
        assert "Processor 'Gh\\x1bost' is no longer in the model" in report
        assert report.count("\nSummary:") == 1
