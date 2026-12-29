"""Apply's staged write and the run around it (``--expect-plan``).

Every case compares the bytes of the **whole project directory** before and after: an applied run moves exactly the
model files and the approvals file it planned; a dry run, a refusal and a rolled-back run move none. Each failure is
injected at one place -- a rename, a restore, a file changed between the plan and the staging, a planned text that
does not read back -- and the requirements import's own staged write is driven through the same failing rename for
the parity of the two copies of the pattern. The approvals' own cases are ``test_requirement_links_apply.py``'s; the
models are synthetic (``trace_models``).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from model_builders import need, needs_document, parse_own_names
from model_files import make_empty_model_root
from swcraft_tools import trace_apply
from swcraft_tools.requirements_import import apply_requirements_import, plan_requirements_import
from swcraft_tools.trace_apply import TraceApplyError, apply_plan, plan_links_apply
from swcraft_tools.validator import check_requirement_traceability
from swcraft_tools.yaml_load import load_yaml_document
from trace_models import CTL, OUT, TOP, ApplyProject, apply_model, failing_replace, tree

CTL_FILE = "model/swc/app/Ctl.yaml"


def no_staging(directory: Path) -> bool:
    return not [path for path in directory.rglob("*") if path.name.endswith(".tmp")]


@pytest.fixture
def project(tmp_path: Path) -> ApplyProject:
    return ApplyProject(tmp_path, apply_model())


@pytest.fixture
def two_files(project: ApplyProject) -> ApplyProject:
    """A plan that writes one model file (a confirm and a new link on ``Ctl``) and the approvals file's marks."""
    project.write(project.approve({"SR-1": CTL, "SR-2": OUT}))
    return project


def test_an_applied_run_writes_the_model_file_and_the_marks_alone(two_files: ApplyProject) -> None:
    before = tree(two_files.dir)
    run = two_files.run()
    assert run.written == (CTL_FILE, two_files.file)
    after = tree(two_files.dir)
    assert {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)} == {
        CTL_FILE,
        two_files.file,
    }
    assert after[CTL_FILE] == run.plan.model_files[0].text.encode("utf-8")
    component = load_yaml_document(after[CTL_FILE].decode("utf-8"))
    assert component["satisfies"] == ["SR-1@2"]
    assert component["ports"][0]["satisfies"] == ["SR-2@1"]
    assert [approval["applied"] for approval in json.loads(after[two_files.file])["approvals"]] == [True, True]
    assert no_staging(two_files.dir)


def test_the_digest_moves_with_the_planned_text_alone(two_files: ApplyProject) -> None:
    """An element is not fingerprinted: a hand edit of its file between the two runs moves only its text."""
    digest = two_files.run(dry_run=True).plan.digest
    two_files.edit("swc/app/Ctl.yaml", lambda d: d.update(description="edited after the dry run"))
    before = tree(two_files.dir)
    with pytest.raises(TraceApplyError, match=r"^the plan changed since the dry run; run the dry run again$"):
        two_files.run(expect_plan=digest)
    assert tree(two_files.dir) == before


# ---------------------------------------------------------------------------
# A planned text that does not read back
# ---------------------------------------------------------------------------


class TestReadBack:
    def test_a_text_that_is_no_yaml_refuses_with_nothing_written(
        self, two_files: ApplyProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(trace_apply, "edit_satisfies", lambda text, changes: ("name: [unclosed\n", {}))
        before = tree(two_files.dir)
        with pytest.raises(TraceApplyError, match=r"^SWC 'Ctl' would not read back as planned: ParserError$"):
            two_files.run()
        assert tree(two_files.dir) == before

    def test_a_text_that_reads_back_as_another_element_refuses_with_nothing_written(
        self, two_files: ApplyProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_edit = trace_apply.edit_satisfies

        def edit(text: str, changes: Any) -> tuple[str, dict[int, str]]:
            edited, refused = real_edit(text, changes)
            return edited.replace("brake control", "other"), refused

        monkeypatch.setattr(trace_apply, "edit_satisfies", edit)
        before = tree(two_files.dir)
        with pytest.raises(
            TraceApplyError,
            match=r"^SWC 'Ctl': its planned file would not read back as the element it was built from$",
        ):
            two_files.run()
        assert tree(two_files.dir) == before


# ---------------------------------------------------------------------------
# Nothing changed underneath
# ---------------------------------------------------------------------------


def _change_model(project: ApplyProject) -> str:
    project.edit("swc/app/Ctl.yaml", lambda d: d.update(description="edited while Apply ran"))
    return CTL_FILE


def _change_approvals(project: ApplyProject) -> str:
    project.write(project.approve({"SR-1": CTL, "SR-2": OUT, "SR-3": None}))
    return project.file


@pytest.mark.parametrize("change", [_change_model, _change_approvals], ids=["a model file", "the approvals file"])
def test_a_file_changed_between_the_plan_and_the_staging_refuses_with_nothing_written(
    two_files: ApplyProject, change: Callable[[ApplyProject], str]
) -> None:
    plan = plan_links_apply(two_files.project)
    target = change(two_files)
    before = tree(two_files.dir)
    with pytest.raises(TraceApplyError) as caught:
        apply_plan(plan)
    assert str(caught.value) == f"the file {target} changed while Apply ran; run it again"
    assert tree(two_files.dir) == before
    assert no_staging(two_files.dir)


def test_a_link_already_done_is_not_marked_when_it_went_meanwhile(project: ApplyProject) -> None:
    """A link found already written is marked applied only if it still stands when the marks are written."""
    project.write(project.approve({"SR-2": TOP}))
    project.edit("hardware/Top.yaml", lambda d: d.update(satisfies=["SR-2@1"]))
    plan = plan_links_apply(project.project)
    assert [item.reason for item in plan.already_done] == ["already linked as SR-2@1"]
    project.edit("hardware/Top.yaml", lambda d: d.update(satisfies=[]))  # the link removed meanwhile
    before = tree(project.dir)
    with pytest.raises(TraceApplyError, match="the file model/hardware/Top.yaml changed"):
        apply_plan(plan)
    assert tree(project.dir) == before
    assert [item.requirement for item in project.run().plan.writes] == ["SR-2"]


def test_an_applied_run_never_leaves_a_list_naming_a_requirement_twice(project: ApplyProject) -> None:
    """``trace.duplicate-link``: Apply creates no duplicate, and its confirm removes one.

    The link's holder names SR-2 already, at another version: the approval confirms it in place, nothing is
    appended. The confirm's holder holds SR-1 at both the old and the current version (a duplicate written by hand):
    the old member goes and the current one is not written twice. The model is refused by the rule before the run and
    passes it after.
    """
    project.edit("swc/app/Ctl.yaml", lambda d: d.update(satisfies=["SR-1@1", "SR-1@2"]))
    project.edit("swc/app/Ctl.yaml", lambda d: d["ports"][0].update(satisfies=["SR-2@7"]))
    project.write(project.approve({"SR-1": CTL, "SR-2": OUT}))
    assert [record.target for record in _duplicates(project)] == ["SR-1"]

    project.run()

    component = load_yaml_document((project.root / "swc" / "app" / "Ctl.yaml").read_text(encoding="utf-8"))
    assert component["satisfies"] == ["SR-1@2"]
    assert component["ports"][0]["satisfies"] == ["SR-2@1"]
    assert _duplicates(project) == []


def _duplicates(project: ApplyProject) -> list[Any]:
    """The ``trace.duplicate-link`` findings of *project*'s model, as ``check-model`` mints them."""
    records = check_requirement_traceability(str(project.root)).records
    return [record for record in records if record.rule == "trace.duplicate-link"]


# ---------------------------------------------------------------------------
# The rollback
# ---------------------------------------------------------------------------


class TestTheRollback:
    @pytest.mark.parametrize("failing", [1, 2], ids=["the model file", "the approvals file"])
    def test_a_failing_rename_leaves_every_file_at_its_prior_bytes(
        self, two_files: ApplyProject, monkeypatch: pytest.MonkeyPatch, failing: int
    ) -> None:
        before = tree(two_files.dir)
        calls = failing_replace(monkeypatch, failing)
        with pytest.raises(OSError, match="injected rename failure"):
            two_files.run()
        assert [Path(call).name for call in calls][-1] == ["Ctl.yaml", two_files.approvals.name][failing - 1]
        assert tree(two_files.dir) == before
        assert no_staging(two_files.dir)

    def test_a_failing_restore_is_named_project_relative_and_the_rest_restored(
        self, two_files: ApplyProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        before = tree(two_files.dir)
        failing_replace(monkeypatch, 2)
        real_write_bytes = Path.write_bytes

        def write_bytes(self: Path, data: bytes) -> int:
            if self.name == "Ctl.yaml":
                raise OSError("injected restore failure")
            return real_write_bytes(self, data)

        monkeypatch.setattr(Path, "write_bytes", write_bytes)
        with pytest.raises(OSError, match="injected rename failure") as caught:
            two_files.run()
        assert caught.value.__notes__ == [f"the rollback could not restore: {CTL_FILE}"]
        after = tree(two_files.dir)
        assert after[CTL_FILE] != before[CTL_FILE]  # the one restore that failed
        del after[CTL_FILE], before[CTL_FILE]
        assert after == before
        assert str(two_files.dir) not in caught.value.__notes__[0]

    def test_the_parity_with_the_requirements_import(
        self, two_files: ApplyProject, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both copies of the staged pattern, through the same failing second rename, restore the same state."""
        root = make_empty_model_root(tmp_path / "import")
        (root / "requirements").mkdir(exist_ok=True)
        (root / "requirements/SWR-1.yaml").write_text(
            "id: SWR-1\ntitle: Old\ndescription: Text.\nreq_type: req\nversion: 1\nsource: external\nbaseline: SRS-1\n",
            encoding="utf-8",
            newline="\n",
        )
        selected = parse_own_names(json.dumps(needs_document(need("SWR-1"), need("SWR-2"))))
        import_plan = plan_requirements_import(root, selected)
        assert len(import_plan.writes) == 2

        outcomes = []
        for directory, run in (
            (two_files.dir, lambda: two_files.run()),
            (root, lambda: apply_requirements_import(import_plan)),
        ):
            before = tree(directory)
            with monkeypatch.context() as patch:
                failing_replace(patch, 2)
                with pytest.raises(OSError) as caught:
                    run()
            outcomes.append((tree(directory) == before, no_staging(directory), str(caught.value)))
        assert outcomes == [(True, True, "injected rename failure")] * 2
