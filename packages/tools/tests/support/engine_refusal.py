"""Send a change set the editing engine must refuse, and assert the refusal is the whole effect.

The refusal is the engine's answer: an ``errorResult`` with its protocol code, the model tree left byte for
byte as it was, and exactly one rejection record appended to the project's audit log.

Example::

    response = refused(project, create("mapping_sets", "9Sets", {"name": "9Sets", "maps": []}))
    assert response["error"] == "invalid-identifier"
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from engine_model import send
from swcraft_tools.auditor import AuditLog
from swcraft_tools.editing.audit import AUDIT_FILENAME, CHANGE_SET_REJECTED
from swcraft_tools.project import require_project


def model_tree(root: Path) -> dict[str, bytes]:
    """Return every file under *root* as its POSIX relative path and its bytes."""
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def rejections(project: Path) -> int:
    """Return how many rejection records the audit log of *project* holds."""
    log = Path(require_project(str(project / "swcraft.yaml")).resolved_dist_root) / AUDIT_FILENAME
    return [entry["operation"] for entry in AuditLog(str(log)).get_entries()].count(CHANGE_SET_REJECTED)


def refused(project: Path, *operations: Mapping[str, Any]) -> dict[str, Any]:
    """Send *operations* as one change set against *project* and return the engine's refusal.

    Asserts the response is an error, the model root is byte-identical and one rejection record was appended.
    """
    model_root = Path(require_project(str(project / "swcraft.yaml")).resolved_model_root)
    before = model_tree(model_root)
    prior = rejections(project)

    response = send(project, *operations)

    assert "error" in response, response
    assert model_tree(model_root) == before
    assert rejections(project) == prior + 1
    return response


def fields_named(response: Mapping[str, Any]) -> list[str]:
    """Return the field steps of every address *response* names, in order."""
    return [step["field"] for address in response["addresses"] for step in address.get("path", []) if "field" in step]
