"""Projects for the links store's tests: the cycle's model, its requirements written by the product's import.

:func:`imported_project` runs ``swcraft import requirements`` in process over :func:`store_model`;
:func:`write_store_file` writes a store file as the tab does, if the file still holds the bytes it read, through the
store's one writer (:func:`~swcraft_tools.requirement_links.update_store_file`); :func:`write_approvals` and
:func:`write_proposals` write one file through it, and :func:`write_store` a document's two. Generic names only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from cli_runner import run_swcraft
from model_builders import answer_own_names
from swcraft_tools.model_state import load_model_state
from swcraft_tools.project import SwcraftProject, require_project
from swcraft_tools.requirement_links import (
    APPROVALS_SUFFIX,
    PROPOSALS_SUFFIX,
    ApprovalsFile,
    ProposalsFile,
    StoreWriteRefusal,
    approvals_bytes,
    context_fingerprint,
    document_stem,
    link_fingerprint,
    proposals_bytes,
    store_file_name,
    update_store_file,
)
from trace_models import (
    CYCLE_REQUIREMENTS,
    TraceModel,
    approvals_file,
    cycle_model,
    cycle_need,
    cycle_needs,
    person_approval,
    write_project,
)

PLANT = "Plant Spec"
PLATFORM = "Platform Spec"
PUMP = {"kind": "swc", "owner": None, "name": "Pump"}
P_FLOW = {"kind": "port", "owner": "Pump", "name": "pFlow"}
TASK = {"kind": "task", "owner": None, "name": "Task10ms"}
GONE = {"kind": "swc", "owner": None, "name": "Gone"}
#: The external component of :func:`store_model`: a stub, never linkable.
OUTSIDE = {"kind": "swc", "owner": None, "name": "Outside"}

#: The two documents' stems that collide: a real 8-hex-digit collision.
COLLIDING_DOCUMENTS = ("Spec,?/=,A", "Spec?;;=+A")


def store_model() -> TraceModel:
    """The cycle's model with an external component and an external interface, which are never linkable."""
    model = cycle_model()
    model.component("Outside", external=True)
    model.external_interface("IOutside", data_elements=["value"])
    return model


def cycle_needs_filled() -> list[dict[str, Any]]:
    """The cycle's needs, ``PL-2`` with every filled field: a level, a revision and a parent."""
    return [
        cycle_need(row[0], **({"asil": "B", "revision": "r7", "derived_from": ["PL-1"]} if row[0] == "PL-2" else {}))
        for row in CYCLE_REQUIREMENTS
    ]


def imported_project(
    project_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    needs: list[dict[str, Any]] | None = None,
    model: TraceModel | None = None,
    context: tuple[str, ...] = (),
) -> SwcraftProject:
    """*model* (:func:`store_model`) as a project, *needs* (:func:`cycle_needs_filled`) imported into it.

    The answers read SWCraft's own names, *context* the fields kept beside them.
    """
    manifest = write_project(model or store_model(), project_dir)
    # One file name for every project, so two projects of one test hold the same manifest.
    source = project_dir.parent / f"{project_dir.name}-needs" / "needs.json"
    source.parent.mkdir()
    source.write_text(json.dumps(cycle_needs(*(needs or cycle_needs_filled()))), encoding="utf-8", newline="\n")
    answer_own_names(manifest, source, context=context)
    argv = [
        "import",
        "requirements",
        "--source",
        str(source),
        "--project",
        str(manifest),
    ]
    code, out, err = run_swcraft(argv, monkeypatch, capsys)
    assert code == 0, out + err
    return require_project(str(manifest))


def requirements_of(project: SwcraftProject) -> dict[str, Any]:
    """The project's requirements by id."""
    return {
        requirement.id: requirement for requirement in load_model_state(project.resolved_model_root)["requirements"]
    }


def approval(project: SwcraftProject, identifier: str, target: dict[str, Any] | None, **marks: Any) -> dict[str, Any]:
    """A person's approval of *identifier* at its current version and link fingerprint."""
    return person_approval(requirements_of(project)[identifier], target, **marks)


def proposal(project: SwcraftProject, identifier: str, **slot: Any) -> dict[str, Any]:
    """The AI's proposal of *identifier* at its current version and fingerprints; *slot* its group or unclear."""
    requirement = requirements_of(project)[identifier]
    return {
        "requirement": identifier,
        "version": requirement.version,
        "fingerprint": link_fingerprint(requirement),
        "context": context_fingerprint(requirement, project.requirements_import),
        "by": "ai",
        **slot,
    }


def handed_part(token: str, requirements: list[str], client: str | None = None) -> dict[str, Any]:
    """A handed part of a proposals file: its *token*, *requirements* and *client*."""
    return {"token": token, "requirements": requirements, "client": client, "model": "unknown"}


def write_store_file(project: SwcraftProject, stem: str, suffix: str, data: bytes, expected: bytes | None) -> None:
    """Write *data* as the document *stem*'s file under its lock, if the file on disk still holds *expected*.

    Raises:
        StoreWriteRefusal: the lock is held, or the file differs from *expected* (``None``: absent); it is unchanged.
    """
    file = store_file_name(stem, suffix)

    def change(current: bytes | None) -> tuple[bytes, None]:
        if current != expected:
            raise StoreWriteRefusal(file, "changed on disk since it was read: read it again, then write")
        return data, None

    update_store_file(project, stem, suffix, change)


def write_proposals(project: SwcraftProject, proposals: ProposalsFile, expected: bytes | None) -> bytes:
    """Write *proposals* to its document's file if that file still holds *expected*; return the bytes written."""
    data = proposals_bytes(proposals)
    write_store_file(project, document_stem(proposals.document), PROPOSALS_SUFFIX, data, expected)
    return data


def write_approvals(project: SwcraftProject, approvals: ApprovalsFile, expected: bytes | None) -> bytes:
    """Write *approvals* to its document's file if that file still holds *expected*; return the bytes written."""
    data = approvals_bytes(approvals)
    write_store_file(project, document_stem(approvals.document), APPROVALS_SUFFIX, data, expected)
    return data


def write_store(
    project: SwcraftProject,
    document: str | None,
    approvals: list[Any],
    proposals: list[Any],
    parts: list[Any] | None = None,
) -> tuple[bytes, bytes]:
    """Write *document*'s approvals and proposals files, both absent before; return their bytes.

    *parts* are the handed parts (none by default).
    """
    written_approvals = write_approvals(project, approvals_file(document, approvals), None)
    written_proposals = write_proposals(
        project,
        ProposalsFile.model_validate(
            {
                "kind": "requirement-link-proposals",
                "formatVersion": 1,
                "document": document,
                "proposals": proposals,
                "parts": parts or [],
                "openPart": None,
            }
        ),
        None,
    )
    return written_approvals, written_proposals
