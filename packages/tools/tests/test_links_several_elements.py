"""A requirement the AI names for two elements, from its hand-in to the trace page, on the product's own paths.

The model is the links store's (:func:`link_store_support.store_model`), its requirements written by the product's
import; the AI's hand-in goes through :func:`propose_links`, the MCP tool's one call, the approvals through the
store's one writer, entry for entry as the tab writes them, and the links through ``swcraft links apply`` and
``swcraft generate trace``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from cli_runner import run_swcraft
from link_store_support import PLANT, imported_project, write_approvals
from swcraft_tools.editing.read import RESPONSE_BUDGET_WIRE_BYTES
from swcraft_tools.project import SwcraftProject
from swcraft_tools.requirement_link_parts import LinkAsk, PartBound, propose_links
from swcraft_tools.requirement_links import document_stem, read_proposals
from swcraft_tools.writer.trace_page import DATA_SCRIPT_ID
from swcraft_tools.yaml_load import load_yaml_document
from trace_models import approvals_file, tree

#: The requirement the AI names for both components.
BOTH = "PL-3"


def _satisfies(project: SwcraftProject, component: str) -> list[str]:
    path = Path(project.resolved_model_root) / "swc" / "app" / f"{component}.yaml"
    return list(load_yaml_document(path.read_text(encoding="utf-8")).get("satisfies", []))


def _hand_in(project: SwcraftProject) -> None:
    """Hand in Plant's part: every requirement in ``Pump``'s group, :data:`BOTH` in ``Valve``'s too."""
    ask = PartBound(budget=RESPONSE_BUDGET_WIRE_BYTES, size=20)
    answer = propose_links(project, LinkAsk(document=PLANT), ask)
    ids = [entry["id"] for entry in answer["part"]["requirements"]]
    assert BOTH in ids, "the premise: the part holds the requirement"
    groups = [
        {"element": "swc:Pump", "requirements": ids, "reason": "it delivers the flow"},
        {"element": "swc:Valve", "requirements": [BOTH], "reason": "it limits the flow"},
    ]
    hand_in = {"token": answer["part"]["token"], "model": "unknown", "groups": groups, "unclear": []}
    reply = propose_links(project, LinkAsk(document=PLANT, hand_in=hand_in), ask)
    assert reply["handed_in"]["requirements"] == len(ids)


def _approve_both(project: SwcraftProject) -> None:
    """Approve both groups' links of :data:`BOTH`, one approval per link, as the tab writes a group's approval."""
    stored = read_proposals(project, document_stem(PLANT))
    assert stored is not None
    approvals: list[dict[str, Any]] = [
        {
            "requirement": entry.requirement,
            "version": entry.version,
            "fingerprint": entry.fingerprint,
            "target": entry.group.target.model_dump(),
            "proposedBy": "ai",
        }
        for entry in stored.content.proposals
        if entry.requirement == BOTH and entry.group is not None and entry.group.target is not None
    ]
    assert [approval["target"]["name"] for approval in approvals] == ["Pump", "Valve"]
    write_approvals(project, approvals_file(PLANT, approvals), None)


def _trace_sites(project: SwcraftProject, manifest: str, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> list[Any]:
    code, out, err = run_swcraft(["generate", "trace", "--project", manifest], monkeypatch, capsys)
    assert code == 0, out + err
    page = (Path(project.resolved_dist_root) / "trace.html").read_text(encoding="utf-8")
    opening = f'<script type="application/json" id="{DATA_SCRIPT_ID}">'
    data = json.loads(page.split(opening, 1)[1].split("</script>", 1)[0])
    elements = data["elements"]
    return [
        {**site, "element": elements[site["element"]]["name"]} for site in data["sites"] if site["requirement"] == BOTH
    ]


def test_a_requirement_in_two_groups_becomes_two_links_of_the_model_and_the_trace_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = imported_project(tmp_path / "project", monkeypatch, capsys)
    manifest = str(Path(project.resolved_project_root) / "swcraft.yaml")
    _hand_in(project)
    _approve_both(project)

    code, out, err = run_swcraft(["links", "apply", "--dry-run", "--project", manifest], monkeypatch, capsys)
    assert (code, err) == (0, "")
    assert "Summary: 2 written, 0 confirmed, " in out
    (digest,) = [line.removeprefix("Plan: ") for line in out.splitlines() if line.startswith("Plan: ")]
    code, out, err = run_swcraft(
        ["links", "apply", "--expect-plan", digest, "--project", manifest], monkeypatch, capsys
    )
    assert (code, err) == (0, ""), out
    assert _satisfies(project, "Pump") == ["PL-1@1", f"{BOTH}@1"]
    assert _satisfies(project, "Valve") == [f"{BOTH}@1"]

    model = Path(project.resolved_model_root)
    before = tree(model)
    code, out, err = run_swcraft(["links", "apply", "--project", manifest], monkeypatch, capsys)
    assert (code, err) == (0, "")
    assert "Summary: 0 written, 0 confirmed, 0 rejected, 2 already done, " in out
    assert tree(model) == before

    sites = _trace_sites(project, manifest, monkeypatch, capsys)
    assert sorted(site["element"] for site in sites) == ["Pump", "Valve"]
    assert all(site["confirmed"] for site in sites)
