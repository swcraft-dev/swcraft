"""The working cycle, end to end: import, approve, Apply, and import again.

The ARXML oracle (an Apply of the store's approvals changes no ARXML byte and no value but ``satisfies``) and the
import's report on the cycle's re-import. Every step is the product's own: the requirements import's plan and apply,
the store's own writer and :func:`~swcraft_tools.trace_apply.run_links_apply`. The model is synthetic
(``trace_models.cycle_model``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from link_store_support import write_approvals
from model_builders import parse_own_names
from swcraft_tools.cli import main
from swcraft_tools.model_state import load_model_state
from swcraft_tools.project import SwcraftProject, require_project
from swcraft_tools.requirement_links import ApprovalsFile, link_fingerprint
from swcraft_tools.requirements_import import (
    ImportPlan,
    apply_requirements_import,
    plan_requirements_import,
    render_report,
)
from swcraft_tools.trace_address import TargetAddress
from swcraft_tools.trace_apply import ApplyRun, run_links_apply
from swcraft_tools.yaml_load import load_yaml_document
from trace_models import CYCLE_REQUIREMENTS, cycle_model, cycle_need, cycle_needs, write_project, writer_form

VALVE = TargetAddress("swc", None, "Valve")
P_SERVICE = TargetAddress("port", "Pump", "pService")
RUN_VALVE = TargetAddress("runnable", "Valve", "Run_Valve")
I_SERVICE = TargetAddress("interface", None, "IService")
PLANT = TargetAddress("composition", None, "Plant")
TASK = TargetAddress("task", None, "Task10ms")
MCU = TargetAddress("processor", None, "Mcu")
CORE = TargetAddress("core", None, "Core0")
RAM = TargetAddress("memory", None, "Ram")
PARTITION = TargetAddress("partition", None, "AppPart")


class Cycle:
    """One synthetic project going round the cycle: its model and its imports."""

    def __init__(self, tmp_path: Path) -> None:
        self.dir = tmp_path / "project"
        self.manifest = write_project(cycle_model(), self.dir)
        self.root = self.dir / "model"
        # The model's three links were made against the first delivery, so they are written after its
        # import: a link written ahead of an id's first import makes the import start that id above
        # it, as a requirement returning after a removal (the complete set's returned-id rule).
        held = {relative: self.element(relative) for relative in _CYCLE_LINK_FILES}
        for relative in held:
            self.edit(relative, lambda document, relative=relative: _cycle_links(document, relative, None))
        self.import_needs(*(cycle_need(row[0]) for row in CYCLE_REQUIREMENTS))
        for relative, document in held.items():
            links = _cycle_links(document, relative, None)
            self.edit(
                relative, lambda document, relative=relative, links=links: _cycle_links(document, relative, links)
            )
        writer_form(self.root)

    @property
    def project(self) -> SwcraftProject:
        return require_project(str(self.manifest))

    # -- the steps ---------------------------------------------------------

    def plan_import(self, *needs: dict[str, Any], baseline: str = "Baseline-1") -> ImportPlan:
        return plan_requirements_import(self.root, parse_own_names(json.dumps(cycle_needs(*needs, baseline=baseline))))

    def import_needs(self, *needs: dict[str, Any], baseline: str = "Baseline-1") -> ImportPlan:
        plan = self.plan_import(*needs, baseline=baseline)
        apply_requirements_import(plan)
        return plan

    # -- the model ---------------------------------------------------------

    def element(self, relative: str) -> dict[str, Any]:
        return load_yaml_document((self.root / relative).read_text(encoding="utf-8"))

    def edit(self, relative: str, change: Any) -> None:
        path = self.root / relative
        document = load_yaml_document(path.read_text(encoding="utf-8"))
        change(document)
        path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")

    def satisfies(self, relative: str, *path: str | int) -> list[str]:
        """The ``satisfies`` of the element at *relative*, or of the member *path* names inside it."""
        holder: Any = self.element(relative)
        for step in path:
            holder = holder[step]
        return list(holder.get("satisfies", []))


#: The cycle model's files holding a link (``trace_models.cycle_model``), and where inside each.
_CYCLE_LINK_FILES: dict[str, tuple[str | int, ...]] = {
    "swc/app/Pump.yaml": (),
    "swc/app/Valve.yaml": ("ports", 0),
    "tasks/Task10ms.yaml": (),
}


def _cycle_links(document: dict[str, Any], relative: str, links: list[str] | None) -> list[str]:
    """Set *relative*'s link holder's ``satisfies`` in *document* to *links*, ``None`` removing it; the old links."""
    holder = _holder(document, _CYCLE_LINK_FILES[relative])
    old = list(holder.pop("satisfies", []))
    if links is not None:
        holder["satisfies"] = links
    return old


@pytest.fixture
def cycle(tmp_path: Path) -> Cycle:
    return Cycle(tmp_path)


def _counts(run: ApplyRun) -> dict[str, int]:
    """The ``Summary:`` line's counts by name, *undecided* left out: the approvals leave none undecided."""
    line = next(line for line in run.report.splitlines() if line.startswith("Summary: "))
    decisions, files = line.removeprefix("Summary: ").split("; ")
    counts = {name: int(count) for count, name in (part.split(" ", 1) for part in decisions.split(", "))}
    del counts["undecided"]
    return {**counts, "files": int(files.removesuffix(" files"))}


def _holder(document: dict[str, Any], path: tuple[str | int, ...]) -> dict[str, Any]:
    holder: Any = document
    for step in path:
        holder = holder[step]
    return holder


# ---------------------------------------------------------------------------
# The ARXML oracle
# ---------------------------------------------------------------------------


def _generate_arxml(cycle: Cycle, monkeypatch: pytest.MonkeyPatch) -> bytes:
    monkeypatch.setattr("sys.argv", ["swcraft", "generate", "arxml", "--project", str(cycle.manifest)])
    main()
    return (cycle.dir / "dist" / "model.arxml").read_bytes()


def _without_satisfies(value: Any) -> Any:
    """*value* with every ``satisfies`` key removed, at every depth."""
    if isinstance(value, dict):
        return {key: _without_satisfies(item) for key, item in value.items() if key != "satisfies"}
    if isinstance(value, list):
        return [_without_satisfies(item) for item in value]
    return value


def _values(cycle: Cycle) -> dict[str, Any]:
    """Every element of the model, ``satisfies`` left out at every depth, by its layer and its file's order."""
    state = load_model_state(cycle.root)
    return {
        layer: [_without_satisfies(element.model_dump(mode="json")) for element in elements]
        for layer, elements in state.layers.items()
    }


#: An approval on every kind of target, one requirement each, so that each kind's outcome is its own requirement's.
EVERY_KIND_APPROVED = (
    ("PL-1", P_SERVICE),
    ("PL-2", I_SERVICE),
    ("PL-3", RUN_VALVE),
    ("PL-4", PLANT),
    ("PL-5", VALVE),
    ("PF-1", TASK),
    ("PF-2", RAM),
    ("PF-3", CORE),
    ("PF-4", MCU),
    ("PF-5", PARTITION),
)


def _approve_every_kind(cycle: Cycle) -> None:
    """Write :data:`EVERY_KIND_APPROVED` into the store."""
    _approve(cycle, EVERY_KIND_APPROVED)


def _approve(cycle: Cycle, approved: tuple[tuple[str, TargetAddress], ...]) -> None:
    """Write each ``(requirement, element)`` of *approved* into the store, through the store's own writer."""
    held = {requirement.id: requirement for requirement in load_model_state(cycle.root)["requirements"]}
    by_document: dict[str | None, list[dict[str, Any]]] = {}
    for identifier, address in approved:
        requirement = held[identifier]
        by_document.setdefault(requirement.document, []).append(
            {
                "requirement": identifier,
                "version": requirement.version,
                "fingerprint": link_fingerprint(requirement),
                "target": address.to_json(),
                "proposedBy": "person",
            }
        )
    for document, approvals in by_document.items():
        content = {
            "kind": "requirement-link-approvals",
            "formatVersion": 1,
            "document": document,
            "approvals": approvals,
        }
        write_approvals(cycle.project, ApprovalsFile.model_validate(content), None)


def test_an_apply_from_approvals_on_every_kind_moves_no_arxml_byte_and_no_value_but_satisfies(
    cycle: Cycle, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every kind is approved; the composition's approval alone is not written, since nothing is linked to one."""
    assert {address.kind for _identifier, address in EVERY_KIND_APPROVED} == {
        "swc", "port", "runnable", "interface", "composition", "task", "processor", "core", "memory", "partition",
    }  # fmt: skip
    # PL-1, PF-1 and PF-2 are linked elsewhere by the cycle's model, which would make their approvals stale
    for relative in _CYCLE_LINK_FILES:
        cycle.edit(relative, lambda document, relative=relative: _cycle_links(document, relative, None))
    writer_form(cycle.root)
    before = _generate_arxml(cycle, monkeypatch)
    values = _values(cycle)
    _approve_every_kind(cycle)
    run = run_links_apply(cycle.project, dry_run=False)
    assert _counts(run) == {
        "written": 9,
        "confirmed": 0,
        "rejected": 0,
        "already done": 0,
        "stale": 1,
        "not written": 0,
        "files": 8,
    }
    assert cycle.satisfies("compositions/Plant.yaml") == []
    assert cycle.satisfies("interfaces/IService.yaml") == ["PL-2@1"]
    assert cycle.satisfies("hardware/AppPart.yaml") == ["PF-5@1"]
    assert _generate_arxml(cycle, monkeypatch) == before
    assert not (cycle.dir / "dist" / "model_old.arxml").exists()
    assert _values(cycle) == values


# ---------------------------------------------------------------------------
# The import's report on the cycle's re-import
# ---------------------------------------------------------------------------


def test_the_reimports_report_states_what_changed_line_by_line(cycle: Cycle) -> None:
    _approve(cycle, (("PL-3", VALVE),))
    run_links_apply(cycle.project, dry_run=False)
    plan = cycle.plan_import(
        *(cycle_need(row[0]) for row in CYCLE_REQUIREMENTS if row[0] != "PL-3"),
        cycle_need("PL-3", content="The Valve shall cap the flow to 650 l/h.", asil="B"),
    )
    report = render_report(plan, dry_run=True)
    changed = report.split("\n\n")[1]
    assert changed == (
        "Changed:\n"
        "  PL-3 v1 → v2 (description, asil)\n"
        "    text: numbers 600 → 650; terms added: cap; terms removed: coolant, limit\n"
        "    ASIL set: B"
    )
    assert "Links now needing confirmation:\n  SWC 'Valve' satisfies 'PL-3@1'\n" in report
