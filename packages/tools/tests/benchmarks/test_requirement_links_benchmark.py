"""``swcraft links`` at the scale of a large project: report-only, with no assertion on time.

``python scripts/dev.py benchmark`` runs it (``-m benchmark``, deselected from the fast gate). The model is
``trace_models.scale_model``'s with 13 000 requirements, 4 000 of them in one document, and 150 components of 10
ports and 3 runnables each -- synthetic and deterministic, written as YAML at test time and never committed. The
store holds an approval for every requirement of the large document, each onto a component; ``links view`` reads it
and ``links apply`` writes it into the model.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from cli_runner import run_swcraft
from link_store_support import write_approvals
from swcraft_tools.model_state import load_model_state
from swcraft_tools.project import require_project
from swcraft_tools.requirement_links import ApprovalsFile, link_fingerprint
from trace_models import LARGE_DOCUMENT, scale_model, write_project

REQUIREMENTS = 13_000
LARGE = 4_000
COMPONENTS = 150
#: The large document's requirements ``scale_model`` links (every third), each named onto another component at offset 1.
LINKED_ELSEWHERE = len(range(0, LARGE, 3))


def _large_project(tmp_path: Path, *, offset: int = 0) -> Path:
    """The large model with an approval for every requirement of its large document; return its manifest.

    The ``i``-th approval names component ``(i + offset) % COMPONENTS``: at no offset every third one names the
    component the model already links it to, at offset 1 every third one names another (:data:`LINKED_ELSEWHERE`).
    """
    model = scale_model(requirements=REQUIREMENTS, components=COMPONENTS, large_document=LARGE)
    manifest = write_project(model, tmp_path / "project")
    project = require_project(str(manifest))
    large = [
        requirement
        for requirement in load_model_state(project.resolved_model_root)["requirements"]
        if requirement.document == LARGE_DOCUMENT
    ]
    assert len(large) == LARGE
    approvals = [
        {
            "requirement": requirement.id,
            "version": requirement.version,
            "fingerprint": link_fingerprint(requirement),
            "target": {"kind": "swc", "owner": None, "name": f"Unit{(index + offset) % COMPONENTS}"},
            "proposedBy": "person",
        }
        for index, requirement in enumerate(large)
    ]
    write_approvals(
        project,
        ApprovalsFile.model_validate(
            {
                "kind": "requirement-link-approvals",
                "formatVersion": 1,
                "document": LARGE_DOCUMENT,
                "approvals": approvals,
            }
        ),
        None,
    )
    return manifest


@pytest.mark.benchmark(group="requirement_links")
def test_benchmark_links_view_at_the_large_scale(
    benchmark: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = _large_project(tmp_path)
    argv = ["links", "view", "--format", "json", "--project", str(manifest)]

    code, out, err = benchmark.pedantic(run_swcraft, args=(argv, monkeypatch, capsys), rounds=1, iterations=1)

    assert (code, err) == (0, "")
    view = json.loads(out)
    assert len(view["requirements"]) == REQUIREMENTS
    (row,) = [row for row in view["documents"] if row["document"] == LARGE_DOCUMENT]
    assert row["counts"]["approved"] == LARGE and view["problems"] == []
    print("\n--- swcraft links view at the large scale ---")
    print(f"requirements = {REQUIREMENTS}, in the large document = {LARGE}, components = {COMPONENTS}")
    print(f"elements = {len(view['elements'])}, documents = {len(view['documents'])}, bytes = {len(out.encode())}")
    print(f"seconds = {benchmark.stats.stats.max:.1f}")


@pytest.mark.benchmark(group="requirement_links")
def test_benchmark_links_apply_at_the_large_scale(
    benchmark: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``links apply`` of the large document's approvals onto the components: one plan, one write.

    Every approval of a requirement the model links to another component is stale; the others are written.
    """
    manifest = _large_project(tmp_path, offset=1)
    argv = ["links", "apply", "--format", "json", "--project", str(manifest)]

    code, out, err = benchmark.pedantic(run_swcraft, args=(argv, monkeypatch, capsys), rounds=1, iterations=1)

    assert (code, err) == (0, "")
    summary = json.loads(out)["summary"]
    assert (summary["written"], summary["alreadyDone"], summary["stale"]) == (
        LARGE - LINKED_ELSEWHERE,
        0,
        LINKED_ELSEWHERE,
    )
    assert summary["files"] == COMPONENTS - COMPONENTS // 3  # a component ``3k + 1`` is named by stale ones only
    print("\n--- swcraft links apply at the large scale ---")
    print(f"approvals = {LARGE}, written = {summary['written']}, stale = {summary['stale']}")
    print(f"model files = {summary['files']}")
    print(f"bytes = {len(out.encode())}, seconds = {benchmark.stats.stats.max:.1f}")
