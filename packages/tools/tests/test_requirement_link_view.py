"""``swcraft links view``'s document: the requirements, the elements and their labels, the counts and the problems.

The model is the working cycle's (:func:`trace_models.cycle_model`), its requirements written by the product's own
import; the store is written by the store's own writer, except a file broken on purpose.

The *Link Requirements* tab's fixtures under ``vscode_extension/src/fixtures/linking/`` are one project's link view, as
``swcraft links view --format json`` prints it, and its store files, as the store's writer writes them; the same with an
approvals file Python refuses and an approval of an external stub (``refused/``); ``swcraft links apply``'s dry run,
applied run and a dry run with nothing left to write over that project, in the argv forms the tab spawns, with the link
view and the store after the applied run (``apply/``); the shared vector of a requirement's several links
(``several/``): another project's link view and store, and each
requirement's links and count as Python decides them; and the two vectors of what a page shows, read by the tab's and
the trace page's tests alike: a requirement text's line breaks and character references (``marks.json``) and the
documents' names (``document-names.json``, by ``trace_page.document_names``). The tests here build them afresh and hold
each committed file byte-equal, so the tab reads what Python writes. They are change detectors, never correctness
proofs: regenerate them deliberately, after reading the difference, with ``.venv/bin/python -m pytest
packages/tools/tests/test_requirement_link_view.py --regenerate-fixtures``.
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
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
    cycle_needs_filled,
    handed_part,
    imported_project,
    proposal,
    requirements_of,
    store_model,
    write_approvals,
    write_store,
)
from model_builders import answer_own_names
from swcraft_tools import requirement_links, trace_apply
from swcraft_tools.link_identity import NEVER_LINKED, AmbiguousIdentityError, requirement_link_sites
from swcraft_tools.project import SwcraftProject, require_project
from swcraft_tools.requirement_links import (
    ApprovalsFile,
    LabelCollisionError,
    StemCollisionError,
    StoredRequirement,
    context_fingerprint,
    document_stem,
    element_label,
    link_fingerprint,
    link_view,
    lock_name,
    read_approvals,
    read_link_model,
    read_proposals,
    requirement_slots,
    store_directory,
    stored_requirements,
)
from swcraft_tools.trace_address import TargetAddress, id_order_key
from swcraft_tools.trace_apply import STALE, plan_links_apply
from swcraft_tools.writer.trace_page import document_names
from trace_models import CYCLE_REQUIREMENTS, cycle_need, cycle_needs, person_approval, port, tree


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> SwcraftProject:
    return imported_project(tmp_path / "project", monkeypatch, capsys)


def _by_id(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {entry["id"]: entry for entry in view["requirements"]}


def _by_label(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {entry["label"]: entry for entry in view["elements"]}


def _document(view: dict[str, Any], value: str | None) -> dict[str, Any]:
    (row,) = [row for row in view["documents"] if row["document"] == value]
    return row


# ---------------------------------------------------------------------------
# The requirements
# ---------------------------------------------------------------------------


def test_the_view_is_its_kind_and_version(project: SwcraftProject) -> None:
    view = link_view(project)
    assert (view["kind"], view["schemaVersion"]) == ("link-view", 1)
    assert set(view) == {"kind", "schemaVersion", "documents", "requirements", "elements", "problems"}


def test_a_requirement_carries_every_filled_field_and_no_empty_one(project: SwcraftProject) -> None:
    rows = _by_id(link_view(project))
    model = requirements_of(project)
    filled = rows["PL-2"]
    assert filled["asil"] == "B"
    assert filled["derived_from"] == list(model["PL-2"].derived_from) and filled["derived_from"]
    assert filled["revision"] == "r7"
    assert filled["document"] == PLANT
    assert filled["version"] == model["PL-2"].version
    assert (filled["title"], filled["description"]) == (model["PL-2"].title, model["PL-2"].description)
    assert filled["fingerprint"] == link_fingerprint(model["PL-2"])
    assert filled["context"] == context_fingerprint(model["PL-2"], project.requirements_import)
    assert filled["delivered"] == [{"name": "type", "value": "req"}]
    plain = rows["PL-3"]
    expected = {"id", "title", "description", "version", "fingerprint", "context", "links", "document", "delivered"}
    assert set(plain) == expected


def test_the_kept_fields_are_type_then_the_context_fields_then_the_status_field(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    extra = {"status": "approved", "rev": "4", "reviewer": "A. Lang", "effort": 3, "tags": ["brake", "abs"]}
    needs = [cycle_need(row[0], **(extra if row[0] == "PL-2" else {})) for row in CYCLE_REQUIREMENTS]
    project = imported_project(tmp_path / "project", monkeypatch, capsys, needs, context=("tags", "reviewer", "rev"))
    rows = _by_id(link_view(project))
    assert rows["PL-2"]["delivered"] == [
        {"name": "type", "value": "req"},
        {"name": "tags", "value": ["brake", "abs"]},
        {"name": "reviewer", "value": "A. Lang"},
        {"name": "rev", "value": "4"},
        {"name": "status", "value": "approved"},
    ]
    assert rows["PL-3"]["delivered"] == [{"name": "type", "value": "req"}]


def test_a_requirement_with_nothing_delivered_carries_no_kept_fields(project: SwcraftProject) -> None:
    (path,) = Path(project.resolved_model_root).rglob("PL-3.yaml")
    text = path.read_text(encoding="utf-8")
    kept = "delivered:\n  type: req\n"
    assert kept in text
    path.write_text(text.replace(kept, ""), encoding="utf-8", newline="\n")
    assert "delivered" not in _by_id(link_view(project))["PL-3"]


def test_the_requirements_are_in_the_id_order_and_no_stub_is_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A parent the delivery does not hold becomes a stub, which is no requirement to link."""
    needs = [cycle_need("PL-2", derived_from=["UP-1"]), cycle_need("PL-1"), cycle_need("PF-1")]
    project = imported_project(tmp_path / "project", monkeypatch, capsys, needs)
    assert any(requirement.stub for requirement in requirements_of(project).values())
    assert [row["id"] for row in link_view(project)["requirements"]] == ["PF-1", "PL-1", "PL-2"]


def test_each_requirement_carries_its_links_in_the_model(project: SwcraftProject) -> None:
    rows = _by_id(link_view(project))
    assert rows["PL-1"]["links"] == [{"element": "swc:Pump", "version": 1}]
    assert rows["PF-1"]["links"] == [{"element": "port:Valve.pFlowIn", "version": 1}]
    assert rows["PF-2"]["links"] == [{"element": "task:Task10ms", "version": 1}]
    assert rows["PL-3"]["links"] == []


# ---------------------------------------------------------------------------
# The elements
# ---------------------------------------------------------------------------


def test_a_port_and_a_runnable_have_their_label_and_full_name(project: SwcraftProject) -> None:
    elements = _by_label(link_view(project))
    port = elements["port:Pump.pFlow"]
    assert (port["kind"], port["fullName"], port["address"]) == ("port", "Pump.pFlow", P_FLOW)
    assert port["description"] == "the delivered coolant flow"
    runnable = elements["runnable:Pump.Run_Pump"]
    assert (runnable["kind"], runnable["fullName"]) == ("runnable", "Pump.Run_Pump")
    assert "ports" not in port and "runnables" not in runnable


def test_a_component_names_its_ports_and_runnables(project: SwcraftProject) -> None:
    pump = _by_label(link_view(project))["swc:Pump"]
    assert (pump["fullName"], pump["address"]) == ("Pump", PUMP)
    assert pump["ports"] == ["pFlow", "pService"]
    assert pump["runnables"] == ["Run_Pump"]


def test_every_kind_a_person_may_link_is_listed_and_no_composition_and_no_stub(project: SwcraftProject) -> None:
    labels = list(_by_label(link_view(project)))
    assert {label.split(":")[0] for label in labels} == {
        "swc",
        "port",
        "runnable",
        "interface",
        "task",
        "processor",
        "core",
        "partition",
        "memory",
    }
    assert "composition:Plant" not in labels
    assert "swc:Outside" not in labels and "interface:IOutside" not in labels
    assert requirement_links.element_label(None) == "none"


# ---------------------------------------------------------------------------
# The store: the counts and the problems
# ---------------------------------------------------------------------------


def test_the_counts_read_the_store_and_the_model(project: SwcraftProject) -> None:
    write_store(
        project,
        PLANT,
        [
            approval(project, "PL-1", PUMP, applied=True),
            approval(project, "PL-2", P_FLOW, stale="changed since you approved it"),
            approval(project, "PL-3", None),
        ],
        [
            proposal(project, "PL-3", group={"target": PUMP, "reason": "the limit"}),
            proposal(project, "PL-4", group={"target": None, "reason": "a grouping"}),
            proposal(project, "PL-5", unclear=[{"target": P_FLOW, "reason": "a"}, {"target": RUN_PUMP, "reason": "b"}]),
        ],
    )
    view = link_view(project)
    assert _document(view, PLANT) == {
        "stem": document_stem(PLANT),
        "document": PLANT,
        "counts": {"requirements": 5, "linked": 1, "approved": 2, "proposed": 1, "unclear": 1},
    }
    assert _document(view, PLATFORM)["counts"] == {
        "requirements": 5,
        "linked": 2,
        "approved": 0,
        "proposed": 0,
        "unclear": 0,
    }
    assert view["problems"] == []


def test_a_proposal_of_a_kind_the_ai_does_not_propose_and_an_approval_of_a_composition_no_longer_hold(
    project: SwcraftProject,
) -> None:
    """An interface, a task or a composition proposed, and a composition approved, are problems and count as nothing.

    An approval of a task holds, since a person may choose one; one of a composition marked applied is the model's
    link, which stays while the model holds it.
    """
    _link_in_model(project, "compositions", "Plant", "PL-1@1")
    write_store(
        project,
        PLANT,
        [
            approval(project, "PL-1", PLANT_COMPOSITION, applied=True),
            approval(project, "PL-2", PLANT_COMPOSITION),
            approval(project, "PL-5", TASK),
        ],
        [
            proposal(project, "PL-3", group={"target": TASK, "reason": "r"}),
            proposal(
                project, "PL-4", unclear=[{"target": PUMP, "reason": "a"}, {"target": PLANT_COMPOSITION, "reason": "b"}]
            ),
        ],
    )
    view = link_view(project)
    plant = document_stem(PLANT)
    approvals, proposals = f"requirement-links/{plant}.approvals.json", f"requirement-links/{plant}.proposals.json"
    expected = [
        (approvals, ("'PL-2'", "composition:Plant", "nothing is linked to a composition")),
        (proposals, ("'PL-3'", "task:Task10ms", "the AI does not propose")),
        (proposals, ("'PL-4'", "composition:Plant", "the AI does not propose")),
    ]
    problems = view["problems"]
    assert len(problems) == len(expected), problems
    for problem, (file, words) in zip(problems, expected, strict=True):
        assert problem.startswith(f"{file}: ") and all(word in problem for word in words), problem
    counts = _document(view, PLANT)["counts"]
    assert (counts["approved"], counts["proposed"], counts["unclear"]) == (2, 0, 0)


@pytest.mark.parametrize("held", [True, False], ids=["held", "removed"])
@pytest.mark.parametrize("applied", [True, False], ids=["applied-link-gone", "pending"])
def test_an_approval_of_a_composition_held_or_removed_no_longer_holds(
    project: SwcraftProject, held: bool, applied: bool
) -> None:
    """Apply re-checks an applied approval whose link the model lost, so the view names it as the tab returns it.

    A removed composition is named never linked too, as the tab and Apply name it.
    """
    if not held:
        (composition,) = (Path(project.resolved_model_root) / "compositions").rglob("Plant.yaml")
        composition.unlink()
    write_store(
        project, PLANT, [approval(project, "PL-2", PLANT_COMPOSITION, **({"applied": True} if applied else {}))], []
    )
    view = link_view(project)
    (problem,) = view["problems"]
    assert "'PL-2'" in problem and "composition:Plant" in problem and NEVER_LINKED in problem, problem
    assert _document(view, PLANT)["counts"]["approved"] == 0


def _link_in_model(project: SwcraftProject, layer: str, name: str, member: str) -> None:
    """Append *member* to the ``satisfies`` of the element *name* of *layer*, which holds none."""
    (path,) = (Path(project.resolved_model_root) / layer).rglob(f"{name}.yaml")
    text = path.read_text(encoding="utf-8")
    path.write_text(text + f"satisfies:\n- {member}\n", encoding="utf-8", newline="\n")


def test_the_documents_are_in_the_document_order_with_no_document_last(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    needs = [cycle_need("PL-1"), cycle_need("PF-1"), {**cycle_need("PL-2"), "document": ""}]
    project = imported_project(tmp_path / "project", monkeypatch, capsys, needs)
    rows = link_view(project)["documents"]
    assert [row["document"] for row in rows] == [PLANT, PLATFORM, None]
    assert rows[-1]["stem"] == "no-document"


def test_each_store_problem_is_one_sentence_naming_its_file(project: SwcraftProject) -> None:
    write_store(
        project,
        PLANT,
        [
            approval(project, "PL-1", GONE),
            {**approval(project, "PL-2", PUMP), "fingerprint": "sha256:" + "0" * 64},
            {**approval(project, "PL-3", PUMP), "requirement": "PL-9"},
            approval(project, "PL-4", PUMP),
        ],
        [
            {**proposal(project, "PL-5", group={"target": PUMP, "reason": "r"}), "fingerprint": "sha256:" + "1" * 64},
            proposal(project, "PL-4", unclear=[{"target": P_FLOW, "reason": "a"}, {"target": GONE, "reason": "b"}]),
        ],
    )
    directory = store_directory(project)
    platform = document_stem(PLATFORM)
    (directory / f"{platform}.proposals.json").write_bytes(b"{not json")
    (directory / "orphan-00000000.approvals.json").write_bytes(b"{}")
    lock = directory / lock_name(platform)
    lock.write_bytes(b"")
    old = time.time() - 3600
    os.utime(lock, (old, old))

    view = link_view(project)

    plant = document_stem(PLANT)
    approvals, proposals = f"requirement-links/{plant}.approvals.json", f"requirement-links/{plant}.proposals.json"
    problems = view["problems"]
    expected: list[tuple[str, tuple[str, ...]]] = [
        (approvals, ("'PL-1'", "swc:Gone", "no longer holds")),
        (approvals, ("'PL-2'", "changed since you approved it")),
        (approvals, ("'PL-9'", "not a requirement of this document")),
        # The writer keeps the entries in the id order.
        (proposals, ("'PL-4'", "swc:Gone", "no longer holds")),
        (proposals, ("'PL-5'", "changed since it was proposed")),
        (f"requirement-links/{platform}.proposals.json", ("(top level): is not JSON",)),
        ("requirement-links/orphan-00000000.approvals.json", ("the model holds no requirement of this file's",)),
    ]
    assert len(problems) == len(expected), problems
    # A dead lock is no problem: the next writer takes it over.
    assert not any(lock.name in problem for problem in problems), problems
    for problem, (file, needles) in zip(problems, expected, strict=True):
        assert problem.startswith(f"{file}: ") and all(needle in problem for needle in needles), problem
        assert "\n" not in problem
    # Only the one approval that still holds counts, and no proposal that does not.
    counts = _document(view, PLANT)["counts"]
    assert (counts["approved"], counts["proposed"], counts["unclear"]) == (1, 0, 0)


def test_an_entry_naming_an_external_stub_says_so(project: SwcraftProject) -> None:
    write_store(project, PLANT, [approval(project, "PL-3", OUTSIDE)], [])
    (problem,) = link_view(project)["problems"]
    assert problem == (
        f"requirement-links/{document_stem(PLANT)}.approvals.json: 'PL-3' names swc:Outside, an external stub, "
        "which is never linked"
    )


def test_an_applied_approval_is_no_problem_when_its_requirement_changes_later(project: SwcraftProject) -> None:
    """The link it wrote is the model's now; only a pending approval is compared with its requirement."""
    write_store(project, PLANT, [approval(project, "PL-1", PUMP, applied=True), approval(project, "PL-3", PUMP)], [])
    model = Path(project.resolved_model_root) / "requirements"
    for identifier in ("PL-1", "PL-3"):
        path = model / f"{identifier}.yaml"
        path.write_text(
            path.read_text(encoding="utf-8").replace("title: ", "title: Changed ", 1), encoding="utf-8", newline="\n"
        )
    view = link_view(project)
    (problem,) = view["problems"]
    assert "'PL-3' changed since you approved it" in problem
    assert _document(view, PLANT)["counts"]["approved"] == 1


def test_an_approvals_file_that_cannot_be_read_is_one_problem(project: SwcraftProject) -> None:
    unreadable = store_directory(project) / f"{document_stem(PLANT)}.approvals.json"
    unreadable.mkdir(parents=True)
    (problem,) = link_view(project)["problems"]
    assert problem.startswith(f"requirement-links/{document_stem(PLANT)}.approvals.json: (top level): cannot be read (")
    assert str(project.resolved_project_root) not in problem


def test_a_link_view_row_counts_every_requirement_form_link_and_skips_an_element_form_one(
    project: SwcraftProject,
) -> None:
    """A link at any version counts, and so does one an external stub holds; an element-form member names none."""
    swc = Path(project.resolved_model_root) / "swc"
    for name, members in (("Outside", ["PL-3@1"]), ("Valve", ["PL-4", "swc:Pump", "PL-3@1"])):
        (path,) = swc.rglob(f"{name}.yaml")
        text = path.read_text(encoding="utf-8")
        path.write_text(
            text + "satisfies:\n" + "".join(f"- {member}\n" for member in members), encoding="utf-8", newline="\n"
        )
    view = link_view(project)
    rows = _by_id(view)
    assert rows["PL-3"]["links"] == [
        {"element": "swc:Outside", "version": 1},
        {"element": "swc:Valve", "version": 1},
    ]
    assert rows["PL-4"]["links"] == [{"element": "swc:Valve", "version": None}]
    assert _document(view, PLANT)["counts"]["linked"] == 3


def _move_to_platform(
    project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> SwcraftProject:
    """Import the cycle's requirements again, ``PL-1`` now in the platform document; return the project read again."""
    needs = [cycle_need(row[0], **({"document": PLATFORM} if row[0] == "PL-1" else {})) for row in CYCLE_REQUIREMENTS]
    root = Path(project.resolved_project_root)
    source = root.parent / "moved.json"
    source.write_text(json.dumps(cycle_needs(*needs, baseline="Baseline-2")), encoding="utf-8", newline="\n")
    manifest = str(root / "swcraft.yaml")
    answer_own_names(Path(manifest), source)
    argv = [
        "import",
        "requirements",
        "--source",
        str(source),
        "--project",
        manifest,
    ]
    assert run_swcraft(argv, monkeypatch, capsys)[0] == 0
    return require_project(manifest)


def test_a_requirement_in_another_document_now_is_gone_from_the_old_one(
    project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_store(project, PLANT, [approval(project, "PL-1", PUMP)], [])
    (problem,) = link_view(_move_to_platform(project, monkeypatch, capsys))["problems"]
    assert problem.startswith(f"requirement-links/{document_stem(PLANT)}.approvals.json: ") and "PL-1" in problem


def test_an_applied_approval_whose_requirement_moved_document_is_no_problem(
    project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The link it wrote is the model's, wherever its requirement is now; the old document counts it no more."""
    write_store(project, PLANT, [approval(project, "PL-1", PUMP, applied=True)], [])
    moved = _move_to_platform(project, monkeypatch, capsys)
    view = link_view(moved)
    assert view["problems"] == []
    assert _document(view, PLANT)["counts"]["approved"] == 0
    assert not [item for item in plan_links_apply(moved).items if item.outcome == STALE]


def test_the_views_problems_and_applys_stale_items_agree_entry_for_entry(project: SwcraftProject) -> None:
    """Both judge an approval by its link fingerprint alone: a hand-edited ``version`` that left it current is none."""
    hand_edited = {**approval(project, "PL-3", PUMP), "version": 7}
    write_store(project, PLANT, [approval(project, "PL-4", PUMP), hand_edited, approval(project, "PL-5", PUMP)], [])
    for identifier in ("PL-4", "PL-5"):
        path = Path(project.resolved_model_root) / "requirements" / f"{identifier}.yaml"
        path.write_text(
            path.read_text(encoding="utf-8").replace("title: ", "title: Changed ", 1), encoding="utf-8", newline="\n"
        )
    problems = link_view(project)["problems"]
    stale = {item.requirement for item in plan_links_apply(project).items if item.outcome == STALE}
    for identifier in ("PL-3", "PL-4", "PL-5"):
        named = [problem for problem in problems if f"'{identifier}' changed since you approved it" in problem]
        assert len(named) == (identifier in stale), (identifier, problems, stale)
    assert stale == {"PL-4", "PL-5"} and len(problems) == 2


# ---------------------------------------------------------------------------
# The refusals, and nothing written
# ---------------------------------------------------------------------------


def test_an_ambiguous_identity_is_refused_naming_the_link_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    model = store_model()
    model.component("Pump", group="other")
    project = imported_project(tmp_path / "project", monkeypatch, capsys, model=model)
    with pytest.raises(AmbiguousIdentityError) as caught:
        link_view(project)
    assert str(caught.value).startswith("the link view is refused") and "name.duplicate-swc" in caught.value.rules


@pytest.mark.parametrize("external", [False, True], ids=["element", "stub"])
def test_two_elements_of_one_label_are_refused_naming_both(
    external: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A '.' in a name loads, so port 'C' of 'A.B' and port 'B.C' of 'A' would both be 'port:A.B.C'."""
    model = store_model()
    model.component("A.B", ports=[port("C", interface=None if external else "IFlow")], external=external)
    model.component("A", ports=[port("B.C", interface="IFlow")])
    project = imported_project(tmp_path / "project", monkeypatch, capsys, model=model)
    with pytest.raises(LabelCollisionError) as caught:
        link_view(project)
    assert caught.value.label == "port:A.B.C"
    assert set(caught.value.addresses) == {TargetAddress("port", "A.B", "C"), TargetAddress("port", "A", "B.C")}


def test_two_documents_of_one_stem_are_refused_naming_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    first, second = COLLIDING_DOCUMENTS
    assert document_stem(first) == document_stem(second)
    needs = [cycle_need("PL-1", document=first), cycle_need("PL-2", document=second)]
    project = imported_project(tmp_path / "project", monkeypatch, capsys, needs)
    with pytest.raises(StemCollisionError) as caught:
        link_view(project)
    assert set(caught.value.documents) == {first, second}


def test_the_view_writes_nothing(project: SwcraftProject) -> None:
    write_store(project, PLANT, [approval(project, "PL-1", PUMP)], [])
    root = Path(project.resolved_project_root)
    before = tree(root)
    link_view(project)
    assert tree(root) == before


def test_an_absent_store_is_no_problem(project: SwcraftProject) -> None:
    assert not store_directory(project).exists()
    view = link_view(project)
    assert view["problems"] == []
    assert not store_directory(project).exists()


# ---------------------------------------------------------------------------
# The tab's fixtures
# ---------------------------------------------------------------------------

TAB_FIXTURES = Path(__file__).parents[3] / "vscode_extension" / "src" / "fixtures" / "linking"

#: The document no store file names, so the tab offers to propose its links.
SERVICE = "Service Spec"
VALVE = {"kind": "swc", "owner": None, "name": "Valve"}
P_SERVICE = {"kind": "port", "owner": "Pump", "name": "pService"}
RUN_PUMP = {"kind": "runnable", "owner": "Pump", "name": "Run_Pump"}
PLANT_COMPOSITION = {"kind": "composition", "owner": None, "name": "Plant"}
FLOW_IN = {"kind": "port", "owner": "Valve", "name": "pFlowIn"}
RAM = {"kind": "memory", "owner": None, "name": "Ram"}
CORE = {"kind": "core", "owner": None, "name": "Core0"}
MCU = {"kind": "processor", "owner": None, "name": "Mcu"}

#: The requirements the fixture adds to the cycle's: ``(id, title, content, document)``.
_TAB_REQUIREMENTS = (
    ("PL-6", "Pump stop", "The Pump shall stop when the coolant flow is lost.", PLANT),
    ("PL-7", "Housing colour", "The housing shall be painted grey.", PLANT),
    ("PL-8", "Valve state", "The Valve state shall be reported every 100 ms.", PLANT),
    ("SV-1", "The Valve shall close", "The Valve shall close on a stored fault.", SERVICE),
    ("SV-2", "Service log", "The pump service shall be logged with its time.", SERVICE),
)


class _Printed:
    """What a command printed since the last read, for :func:`run_swcraft` outside a test's ``capsys``."""

    def __init__(self) -> None:
        self.out = io.StringIO()
        self.err = io.StringIO()

    def readouterr(self) -> SimpleNamespace:
        read = SimpleNamespace(out=self.out.getvalue(), err=self.err.getvalue())
        for stream in (self.out, self.err):
            stream.seek(0)
            stream.truncate()
        return read


@contextmanager
def _outside_a_test() -> Iterator[tuple[pytest.MonkeyPatch, _Printed]]:
    printed = _Printed()
    with pytest.MonkeyPatch.context() as monkeypatch, redirect_stdout(printed.out), redirect_stderr(printed.err):
        yield monkeypatch, printed


#: The token of the tab's handed part.
_TAB_PART = "c" * 32


def _tab_store(project: SwcraftProject) -> dict[str, bytes]:
    """Write the three documents' store files; return each by its name under ``store/``.

    ``Plant Spec`` holds proposals of every shape, ``PL-3`` and ``PL-8`` in ``Valve``'s group, one handed part and one
    approval; ``Platform Spec`` approvals alone: two written into
    the model, one marked applied whose link the model lacks, one marked stale and one at a former fingerprint;
    ``Service Spec`` nothing.
    """
    group = {"reason": "it carries this behaviour"}
    plant_approvals = [{**approval(project, "PL-1", PUMP), "proposedBy": "ai"}]
    plant_proposals = [
        proposal(project, "PL-1", group={**group, "target": PUMP}),
        proposal(
            project,
            "PL-2",
            unclear=[
                {"target": P_SERVICE, "reason": "it offers the reset"},
                {"target": RUN_PUMP, "reason": "it runs the pump"},
            ],
        ),
        proposal(project, "PL-3", group={**group, "target": VALVE}),
        proposal(
            project,
            "PL-4",
            unclear=[
                {"target": FLOW_IN, "reason": "it takes the flow in"},
                {"target": PUMP, "reason": "it is one of the units"},
                {"target": VALVE, "reason": "it is the other unit"},
            ],
        ),
        proposal(project, "PL-5", group={**group, "target": PUMP}),
        proposal(project, "PL-6", group={**group, "target": PUMP}),
        proposal(project, "PL-7", group={"target": None, "reason": "it is not software"}),
        proposal(project, "PL-8", group={"target": VALVE, "reason": "it shuts the valve"}),
    ]
    platform_approvals = [
        approval(project, "PF-1", FLOW_IN, applied=True),
        approval(project, "PF-2", TASK, applied=True),
        approval(project, "PF-3", RAM, stale="Memory 'Ram' is declared twice"),
        approval(project, "PF-4", CORE, applied=True),
        {**approval(project, "PF-5", MCU), "fingerprint": "sha256:" + "1" * 64},
    ]
    plant_part = handed_part(_TAB_PART, [f"PL-{number}" for number in range(1, 9)], "Some Client")
    files: dict[str, bytes] = {}
    for document, approvals, proposals, parts in (
        (PLANT, plant_approvals, plant_proposals, [plant_part]),
        (PLATFORM, platform_approvals, [], None),
    ):
        written = write_store(project, document, approvals, proposals, parts)
        stem = document_stem(document)
        files[f"store/{stem}.approvals.json"], files[f"store/{stem}.proposals.json"] = written
    return files


def _store_files(project: SwcraftProject) -> dict[str, bytes]:
    """Every store file of *project* as it is on disk, by its name under ``store/``; no ``.gitignore``, no lock."""
    directory = store_directory(project)
    return {
        f"store/{path.name}": path.read_bytes()
        for path in sorted(directory.iterdir(), key=lambda path: path.name)
        if path.is_file() and path.name.endswith(".json")
    }


@contextmanager
def _refused_store(project: SwcraftProject) -> Iterator[None]:
    """For the length of the block: Plant's two files broken on purpose, Service's approvals approving an external stub.

    The approvals file's repeated key and the proposals file's ``2.0`` for an integer are what ``JSON.parse`` reads and
    Python's reader refuses, so the link view refuses each file as a whole; ``SV-1``'s approval names :data:`OUTSIDE`.
    Each file is put back as it was afterwards.
    """
    directory = store_directory(project)
    plant = directory / f"{document_stem(PLANT)}.approvals.json"
    original = plant.read_bytes()
    repeated = original.replace(b'"proposedBy": "ai",', b'"proposedBy": "ai",\n      "proposedBy": "ai",', 1)
    assert repeated != original
    plant.write_bytes(repeated)
    proposals = directory / f"{document_stem(PLANT)}.proposals.json"
    proposed = proposals.read_bytes()
    fractional = proposed.replace(b'"version": 2\n', b'"version": 2.0\n', 1)
    assert fractional != proposed
    proposals.write_bytes(fractional)
    stub = ApprovalsFile.model_validate(
        {
            "kind": "requirement-link-approvals",
            "formatVersion": 1,
            "document": SERVICE,
            "approvals": [approval(project, "SV-1", OUTSIDE)],
        }
    )
    write_approvals(project, stub, None)
    try:
        yield
    finally:
        plant.write_bytes(original)
        proposals.write_bytes(proposed)
        (directory / f"{document_stem(SERVICE)}.approvals.json").unlink()


#: The document of the several-links vector.
_SEVERAL_SPEC = "Several Spec"
#: The vector's requirements: ``SE-1`` to ``SE-24`` but ``SE-4`` and ``SE-5``, whose cases ``SE-1`` holds now.
_SEVERAL_IDS = tuple(f"SE-{number}" for number in range(1, 25) if number not in (4, 5))
#: The vector's model links, by the file of the element holding them: ``(file, members)``. A bare member names the
#: requirement at the version it has; one at version 1 names an older one, as the import gives an id a link names at
#: version N the version N + 1.
_SEVERAL_LINKS = (
    ("swc/app/Pump.yaml", ("SE-11", "SE-13@1", "SE-14", "SE-18", "SE-19@1", "SE-20", "SE-23", "SE-24@1")),
    ("tasks/Task10ms.yaml", ("SE-12", "SE-20", "SE-21", "SE-22")),
    ("swc/app/Valve.yaml", ("SE-15", "SE-23")),
)


def _several_store(project: SwcraftProject) -> None:
    """Write the vector's store: each requirement one case of a requirement's links, ``Pump`` and ``Valve`` its AI's.

    ``SE-1`` holds two groups and nothing decided, ``SE-2`` both approved, ``SE-3`` one; ``SE-6`` is decided by a
    person's pick of ``Task10ms``, which its AI did not name; ``SE-7`` is approved as no element,
    ``SE-8`` one link moved to ``Task10ms`` and ``SE-9`` one removed; ``SE-10`` moves a link of an element the model no
    longer holds. Of the model's links: ``SE-11``'s to ``Pump`` came through git beside the approval of ``Valve``,
    ``SE-19``'s the same at an older version, ``SE-12``'s to ``Task10ms`` beside it, ``SE-13``'s to ``Pump`` is the one
    element its AI named, ``SE-14``'s to ``Pump`` is the target of an approval Apply wrote, ``SE-15``'s to ``Valve``
    was moved away, and ``SE-18``'s to ``Pump`` beside a person's pick of ``Task10ms``; ``SE-20``'s link moved to
    ``Task10ms`` and Apply wrote both, ``SE-21``'s moved one came through git, ``SE-22``'s to ``Task10ms`` stands
    beside the approvals of both its elements, Apply wrote both of ``SE-23``'s, and ``SE-24``'s older link to ``Pump``
    is approved again. ``SE-16`` is one group approved, as ever; ``SE-17`` unclear.
    """
    model = requirements_of(project)
    reason = {"reason": "it carries this behaviour"}

    def groups(identifier: str, *targets: dict[str, Any]) -> list[dict[str, Any]]:
        return [proposal(project, identifier, group={**reason, "target": target}) for target in targets]

    def ai(identifier: str, target: dict[str, Any] | None, **marks: Any) -> dict[str, Any]:
        return {**person_approval(model[identifier], target, **marks), "proposedBy": "ai"}

    def person(identifier: str, target: dict[str, Any] | None, **marks: Any) -> dict[str, Any]:
        return person_approval(model[identifier], target, **marks)

    both = ("SE-1", "SE-2", "SE-3", "SE-6", "SE-7", "SE-8", "SE-9", "SE-11", "SE-12", "SE-14", "SE-19")
    both += ("SE-20", "SE-21", "SE-22", "SE-23", "SE-24")
    proposals = [entry for identifier in (*both, "SE-15", "SE-18") for entry in groups(identifier, PUMP, VALVE)]
    proposals += [
        *groups("SE-10", PUMP, GONE),
        *groups("SE-13", PUMP),
        *groups("SE-16", PUMP),
        proposal(project, "SE-17", unclear=[{**reason, "target": PUMP}, {**reason, "target": VALVE}]),
    ]
    approvals = [
        ai("SE-2", PUMP),
        ai("SE-2", VALVE),
        ai("SE-3", PUMP),
        person("SE-6", TASK),
        person("SE-7", None),
        person("SE-8", TASK, instead=VALVE),
        ai("SE-8", PUMP),
        person("SE-9", None, instead=VALVE),
        ai("SE-9", PUMP),
        person("SE-10", TASK, instead=GONE),
        ai("SE-10", PUMP),
        ai("SE-11", VALVE),
        ai("SE-12", VALVE),
        ai("SE-14", PUMP, applied=True),
        ai("SE-14", VALVE),
        person("SE-15", TASK, instead=VALVE),
        ai("SE-16", PUMP),
        person("SE-18", TASK),
        ai("SE-19", VALVE),
        ai("SE-20", PUMP, applied=True),
        person("SE-20", TASK, instead=VALVE, applied=True),
        ai("SE-21", PUMP),
        person("SE-21", TASK, instead=VALVE),
        ai("SE-22", PUMP),
        ai("SE-22", VALVE),
        ai("SE-23", PUMP, applied=True),
        ai("SE-23", VALVE, applied=True),
        ai("SE-24", PUMP),
        ai("SE-24", VALVE),
    ]
    write_store(project, _SEVERAL_SPEC, approvals, proposals)


def _several_vector(scratch: Path, monkeypatch: pytest.MonkeyPatch, printed: _Printed) -> dict[str, bytes]:
    """The shared vector of a requirement's links, by its names under ``several/``: the link view, the store, Python's.

    Python's figures hold each requirement's elements of the AI, whether it is whole, its slots, its own and its
    blocking model links, by label, and how the link view counts it.
    """
    needs = [
        {"id": identifier, "title": f"Several {identifier}", "content": f"It holds {identifier}.", "type": "req"}
        | {"document": _SEVERAL_SPEC}
        for identifier in _SEVERAL_IDS
    ]
    model = store_model()
    for file, identifiers in _SEVERAL_LINKS:
        model.link(file, *identifiers)
    project = imported_project(scratch / "several", monkeypatch, printed, needs, model)
    _several_store(project)
    read = read_link_model(project, refused="the vector")
    side = requirement_links._document_models(read, requirement_link_sites(read.state.layers))[_SEVERAL_SPEC]
    stem = document_stem(_SEVERAL_SPEC)
    counts, _ = requirement_links._requirement_states(project, stem, side)
    proposals, approvals = read_proposals(project, stem), read_approvals(project, stem)
    assert proposals is not None and approvals is not None
    stored = stored_requirements(proposals.content, approvals.content)

    def labels(addresses: tuple[TargetAddress, ...]) -> list[str]:
        return [element_label(address) for address in addresses]

    expected = []
    for identifier, count in counts.items():
        entries = stored.get(identifier, StoredRequirement())
        fingerprint = link_fingerprint(side.requirements[identifier])
        slots = requirement_slots(entries, fingerprint, side.proposable, side.linked.get(identifier, frozenset()))
        expected.append(
            {
                "requirement": identifier,
                "ai": labels(slots.ai),
                "whole": slots.whole,
                "slots": labels(slots.slots),
                "own": labels(slots.own),
                "blocking": labels(slots.blocking),
                "count": count,
            }
        )
    files = {"link-view.json": _link_view_text(project, monkeypatch, printed), **_store_files(project)}
    files["expected.json"] = (json.dumps(expected, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    return {f"several/{name}": data for name, data in files.items()}


#: The run's clock in the write's fixtures, so its Markdown report's time line is the same on every run.
_APPLY_NOW = datetime(2026, 11, 9, 13, 6, 41, tzinfo=timezone(timedelta(hours=1)))

#: The argv's stand-in for the report file's path, which is a scratch file outside the project.
REPORT = "<report>"


def _apply_runs(
    project: SwcraftProject, reports: Path, monkeypatch: pytest.MonkeyPatch, printed: _Printed
) -> dict[str, Any]:
    """The dry run and the applied run of ``swcraft links apply``, in the argv forms the tab spawns, from the project.

    The applied run is bound to the plan the dry run printed; a second dry run after it has nothing left to write
    (``noChange``); each prints its JSON document. Each run's argv (the report's path written as :data:`REPORT`), exit
    code, stdout, stderr and Markdown report.
    """
    monkeypatch.setattr(trace_apply, "_clock", lambda: _APPLY_NOW)
    monkeypatch.chdir(project.resolved_project_root)
    runs: dict[str, Any] = {}
    plan = None
    for key in ("dryRun", "applied", "noChange"):
        report = reports / f"{key}.md"
        bound = [f"--expect-plan={plan}"] if key == "applied" else ["--dry-run"]
        argv = ["links", "apply", "--project", "swcraft.yaml", *bound, "--format", "json", f"--report={report}"]
        code, out, err = run_swcraft(argv, monkeypatch, printed)
        assert code == 0, out + err
        runs[key] = {
            "argv": [*argv[:-1], f"--report={REPORT}"],
            "exit": code,
            "stdout": out,
            "stderr": err,
            "report": report.read_text(encoding="utf-8"),
        }
        if key == "dryRun":
            plan = json.loads(out)["plan"]
    return runs


def _link_view_text(project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, printed: _Printed) -> bytes:
    manifest = str(Path(project.resolved_project_root) / "swcraft.yaml")
    code, out, err = run_swcraft(["links", "view", "--project", manifest, "--format", "json"], monkeypatch, printed)
    assert code == 0, out + err
    return out.encode("utf-8")


#: A requirement text as delivered, and what a page shows of it: its pieces of text, ``None`` for a line break. No case
#: holds the source's inline markup, so the tab's reading and the trace page's agree on each.
MARK_CASES: tuple[tuple[str, list[str | None]], ...] = (
    ("Stop the pump.<br>Then close the valve.", ["Stop the pump.", None, "Then close the valve."]),
    ("A<br/>B<BR />C<Br>D", ["A", None, "B", None, "C", None, "D"]),
    ("Line<br><br>gap<br>", ["Line", None, None, "gap", None]),
    ("<br>", [None]),
    ("flow &lt; 3 &amp;&amp; pressure &gt; 2", ["flow < 3 && pressure > 2"]),
    ("&quot;open&quot; or &apos;shut&apos;&nbsp;valve", ["\"open\" or 'shut'\u00a0valve"]),
    ("&#65;&#x42;&#X43; and &#x1F6A6;", ["ABC and \U0001f6a6"]),
    ("&lt;br&gt; stays text", ["<br> stays text"]),
    ("&amp;lt; once", ["&lt; once"]),
    ("&#7;&#x1F;&#127;&#x85;&#0;", ["&#7;&#x1F;&#127;&#x85;&#0;"]),
    ("&#xD800; &#x110000; &#12345678; &#x;", ["&#xD800; &#x110000; &#12345678; &#x;"]),
    ("<b>bold</b> &copy; &AMP; &amp <br  /> <br/ > <brx>", ["<b>bold</b> &copy; &AMP; &amp <br  /> <br/ > <brx>"]),
    ("plain text", ["plain text"]),
)

#: Document values covering the naming rule: generic segments, an extension, names that collide and grow, names that
#: stay equal when the segments run out, no slash, empty segments.
DOCUMENT_VALUES = (
    "docs/score/time.rst",
    "docs/other/time.rst",
    "requirements/index.rst",
    "features/brake/requirements.md",
    "Spec A",
    "a/same.rst",
    "b/a/same.rst",
    "x/plain.rst",
    "x/plain.md",
    "/leading/slash.txt",
    "folder/",
    "/",
    "module_docs/src-req/Pump Spec.v2.rst",
    "a/b.1",
)


def _display_vectors() -> dict[str, bytes]:
    """``marks.json``, :data:`MARK_CASES`; ``document-names.json``, each of :data:`DOCUMENT_VALUES` and its name."""
    marks = [{"text": text, "shown": shown} for text, shown in MARK_CASES]
    names = [[value, name] for value, name in document_names(DOCUMENT_VALUES).items()]
    return {
        name: (json.dumps(vector, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        for name, vector in (("marks.json", marks), ("document-names.json", names))
    }


def tab_fixtures(scratch: Path) -> dict[str, bytes]:
    """The tab's fixtures, by their name under :data:`TAB_FIXTURES`, built in the empty directory *scratch*.

    ``link-view.json`` and ``store/``: the link view and the store files. ``refused/``: the link view and the store
    while :func:`_refused_store` holds. ``apply/``: ``runs.json``, the three runs of :func:`_apply_runs`, then the link
    view and the store files after the applied run. ``several/``: :func:`_several_vector`.
    """
    needs = cycle_needs_filled() + [
        {"id": identifier, "title": title, "content": content, "type": "req", "document": document}
        for identifier, title, content, document in _TAB_REQUIREMENTS
    ]
    reports = scratch / "reports"
    reports.mkdir()
    with _outside_a_test() as (monkeypatch, printed):
        project = imported_project(scratch / "project", monkeypatch, printed, needs)
        files = {**_tab_store(project), "link-view.json": _link_view_text(project, monkeypatch, printed)}
        with _refused_store(project):
            refused = {"link-view.json": _link_view_text(project, monkeypatch, printed), **_store_files(project)}
        runs = _apply_runs(project, reports, monkeypatch, printed)
        applied = {"link-view.json": _link_view_text(project, monkeypatch, printed), **_store_files(project)}
        files.update(_several_vector(scratch, monkeypatch, printed))
    files.update({f"refused/{name}": data for name, data in refused.items()})
    files.update(_display_vectors())
    files["apply/runs.json"] = (json.dumps(runs, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    files.update({f"apply/{name}": data for name, data in applied.items()})
    return files


def _committed() -> dict[str, bytes]:
    return {
        path.relative_to(TAB_FIXTURES).as_posix(): path.read_bytes()
        for path in sorted(TAB_FIXTURES.rglob("*"), key=lambda path: path.as_posix())
        if path.is_file()
    }


@pytest.fixture(scope="module")
def fresh_tab_fixtures(tmp_path_factory: pytest.TempPathFactory) -> dict[str, bytes]:
    return tab_fixtures(tmp_path_factory.mktemp("tab-fixtures"))


def test_the_tab_s_fixtures_are_what_the_cli_and_the_store_write(fresh_tab_fixtures: dict[str, bytes]) -> None:
    committed = _committed()
    assert sorted(committed) == sorted(fresh_tab_fixtures)
    for name, data in fresh_tab_fixtures.items():
        assert committed[name] == data, name


def test_the_tab_s_fixtures_hold_what_the_tab_s_tests_need(fresh_tab_fixtures: dict[str, bytes]) -> None:
    """Each case :func:`_tab_store` names is there, so an edit of the fixture cannot hollow one out."""
    view = json.loads(fresh_tab_fixtures["link-view.json"])
    assert [row["document"] for row in view["documents"]] == [PLANT, PLATFORM, SERVICE]
    counts = {row["document"]: row["counts"] for row in view["documents"]}
    assert counts[PLANT] == {"requirements": 8, "linked": 1, "approved": 1, "proposed": 5, "unclear": 2}
    assert counts[PLATFORM] == {"requirements": 5, "linked": 2, "approved": 3, "proposed": 0, "unclear": 0}
    assert counts[SERVICE] == {"requirements": 2, "linked": 0, "approved": 0, "proposed": 0, "unclear": 0}
    (problem,) = view["problems"]
    assert problem.startswith(f"requirement-links/{document_stem(PLATFORM)}.approvals.json: ") and "PF-5" in problem
    assert not any(name.endswith(".gitignore") for name in fresh_tab_fixtures)
    # The refused store: Plant's two files refused as a whole, SV-1's approval naming an external stub.
    refused = json.loads(fresh_tab_fixtures["refused/link-view.json"])["problems"]
    plant, service = (f"requirement-links/{document_stem(name)}.approvals.json: " for name in (PLANT, SERVICE))
    assert any(line.startswith(plant + "/approvals/0/proposedBy: ") for line in refused), refused
    proposals = f"requirement-links/{document_stem(PLANT)}.proposals.json: /proposals/0/version: "
    assert any(line.startswith(proposals) for line in refused), refused
    assert service + "'SV-1' names swc:Outside, an external stub, which is never linked" in refused
    # The write: a dry run with a link to write, the applied run bound to its plan, Apply's marks after it.
    runs = json.loads(fresh_tab_fixtures["apply/runs.json"])
    dry_run, applied, no_change = (json.loads(runs[key]["stdout"]) for key in ("dryRun", "applied", "noChange"))
    assert runs["applied"]["argv"][4] == "--expect-plan=" + dry_run["plan"]
    assert dry_run["dryRun"] and dry_run["summary"]["written"] == 1 and not dry_run["summary"]["noChange"]
    # The applied run prints the plan it wrote, the dry run's, as its document.
    assert not applied["dryRun"] and applied["plan"] == dry_run["plan"]
    assert {key: value for key, value in applied.items() if key != "dryRun"} == {
        key: value for key, value in dry_run.items() if key != "dryRun"
    }
    assert no_change["summary"]["noChange"]
    assert all(run["report"].startswith("# Write links to the model\n") for run in runs.values())
    after = _by_id(json.loads(fresh_tab_fixtures["apply/link-view.json"]))
    assert after["PF-4"]["links"] == [{"element": "core:Core0", "version": 1}]
    # PL-3 and PL-8 in Valve's group, as a hand-in saves them, before and after Apply's rewrite of the approvals file.
    plant = document_stem(PLANT)
    for prefix in ("store", "apply/store"):
        proposals = json.loads(fresh_tab_fixtures[f"{prefix}/{plant}.proposals.json"])
        valve = [entry for entry in proposals["proposals"] if entry.get("group", {}).get("target") == VALVE]
        assert [entry["requirement"] for entry in valve] == ["PL-3", "PL-8"]


#: Each case of the several-links vector: its AI's elements, whole, slots, own and blocking model links, and count.
_SEVERAL_CASES: dict[str, tuple[list[str], bool, list[str], list[str], list[str], str | None]] = {
    "SE-1": (["swc:Pump", "swc:Valve"], False, ["swc:Pump", "swc:Valve"], [], [], "proposed"),
    "SE-2": (["swc:Pump", "swc:Valve"], False, ["swc:Pump", "swc:Valve"], [], [], "approved"),
    "SE-3": (["swc:Pump", "swc:Valve"], False, ["swc:Pump", "swc:Valve"], [], [], "proposed"),
    "SE-6": (["swc:Pump", "swc:Valve"], True, [], [], [], "approved"),
    "SE-7": (["swc:Pump", "swc:Valve"], True, [], [], [], "approved"),
    "SE-8": (["swc:Pump", "swc:Valve"], False, ["swc:Pump", "swc:Valve"], [], [], "approved"),
    "SE-9": (["swc:Pump", "swc:Valve"], False, ["swc:Pump", "swc:Valve"], [], [], "approved"),
    "SE-10": (["swc:Pump"], False, ["swc:Pump", "task:Task10ms"], [], [], "approved"),
    "SE-11": (["swc:Pump", "swc:Valve"], False, ["swc:Pump", "swc:Valve"], ["swc:Pump"], [], "approved"),
    "SE-12": (["swc:Pump", "swc:Valve"], True, [], [], ["task:Task10ms"], "proposed"),
    "SE-13": (["swc:Pump"], True, [], [], ["swc:Pump"], "proposed"),
    "SE-14": (["swc:Pump", "swc:Valve"], False, ["swc:Pump", "swc:Valve"], ["swc:Pump"], [], "approved"),
    "SE-15": (["swc:Pump", "swc:Valve"], True, [], [], ["swc:Valve"], "proposed"),
    "SE-16": (["swc:Pump"], False, ["swc:Pump"], [], [], "approved"),
    "SE-17": ([], False, [], [], [], "unclear"),
    "SE-18": (["swc:Pump", "swc:Valve"], True, [], [], ["swc:Pump"], "approved"),
    "SE-19": (["swc:Pump", "swc:Valve"], False, ["swc:Pump", "swc:Valve"], ["swc:Pump"], [], "proposed"),
    "SE-20": (
        ["swc:Pump", "swc:Valve"],
        False,
        ["swc:Pump", "swc:Valve"],
        ["swc:Pump", "task:Task10ms"],
        [],
        "approved",
    ),
    "SE-21": (["swc:Pump", "swc:Valve"], False, ["swc:Pump", "swc:Valve"], ["task:Task10ms"], [], "approved"),
    "SE-22": (["swc:Pump", "swc:Valve"], True, [], [], ["task:Task10ms"], "approved"),
    "SE-23": (["swc:Pump", "swc:Valve"], False, ["swc:Pump", "swc:Valve"], ["swc:Pump", "swc:Valve"], [], "approved"),
    "SE-24": (["swc:Pump", "swc:Valve"], False, ["swc:Pump", "swc:Valve"], ["swc:Pump"], [], "approved"),
}


def test_the_several_vector_holds_each_case_of_the_reading(fresh_tab_fixtures: dict[str, bytes]) -> None:
    """Whole by each clause, own and not own model links, a moved and a removed link, a vanished ``instead``.

    An own model link decides its slot as an approval does, unless its element names an older version (``SE-19``);
    then the approval of that element decides it (``SE-24``).
    A moved link's element is no slot of its own once the model links it (``SE-20``, ``SE-21``). A whole requirement
    is approved by its one approval or when each element of its AI is decided: not while a group of it is open
    beside a link not its own (``SE-12``, ``SE-15``).
    """
    expected = json.loads(fresh_tab_fixtures["several/expected.json"])
    read = {
        entry["requirement"]: (
            entry["ai"],
            entry["whole"],
            entry["slots"],
            entry["own"],
            entry["blocking"],
            entry["count"],
        )
        for entry in expected
    }
    assert read == _SEVERAL_CASES
    assert [entry["requirement"] for entry in expected] == sorted(_SEVERAL_CASES, key=id_order_key), "the id order"
    view = json.loads(fresh_tab_fixtures["several/link-view.json"])
    (counts,) = [row["counts"] for row in view["documents"] if row["document"] == _SEVERAL_SPEC]
    assert counts == {"requirements": 22, "linked": 12, "approved": 15, "proposed": 6, "unclear": 1}
    (problem,) = view["problems"]
    assert "'SE-10' names swc:Gone, which the model no longer holds" in problem


def regenerate() -> None:
    """Rewrite the tab's fixtures under :data:`TAB_FIXTURES`; ``--regenerate-fixtures`` calls it."""
    for path in TAB_FIXTURES.rglob("*"):
        if path.is_file():
            path.unlink()
    with tempfile.TemporaryDirectory() as scratch:
        fixtures = tab_fixtures(Path(scratch))
    for name, data in fixtures.items():
        target = TAB_FIXTURES / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        print(f"wrote {target}")
