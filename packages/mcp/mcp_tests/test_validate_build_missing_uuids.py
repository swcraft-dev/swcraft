"""The MCP ``validate`` and ``build`` replies keep the first missing-UUID warnings and collapse the rest into one."""

from __future__ import annotations

from pathlib import Path

import pytest
from engine_model import application_component, commit_on_scaffold, create, requirement
from fixed_uuids import remove_uuid_lines
from swcraft_mcp import server
from swcraft_tools import validator

MISSING = "identity.missing-uuid"


def _uuid_less_model(project: Path, components: int) -> list[validator.ConsistencyIssue]:
    """Commit *components* components and a requirement through the engine, strip the UUIDs; return the warnings.

    The requirement is satisfied by nothing, a warning of another rule. *project* is the test's project
    (``tmp_path``, which the server reads) or a probe beside it.
    """
    model_root = project / "model"
    commit_on_scaffold(
        model_root,
        *(create("swc", f"C{index:02d}", application_component(f"C{index:02d}")) for index in range(components)),
        requirement("REQ-1", "Speed", "The speed is published."),
    )
    remove_uuid_lines(model_root)
    return list(validator.check_cross_layer_consistency(model_root).warnings)


@pytest.mark.parametrize("tool", ["validate", "build"])
def test_past_the_bound_the_rest_is_one_entry_and_other_warnings_are_kept(tmp_path: Path, tool: str) -> None:
    findings = _uuid_less_model(tmp_path, server.MISSING_UUID_WARNINGS_SHOWN + 5)
    missing = [finding for finding in findings if finding.rule == MISSING]
    others = [{"message": finding.message, "path": ""} for finding in findings if finding.rule != MISSING]
    assert len(missing) > server.MISSING_UUID_WARNINGS_SHOWN and others

    reply = getattr(server, tool)()

    shown = [{"message": finding.message, "path": ""} for finding in missing[: server.MISSING_UUID_WARNINGS_SHOWN]]
    rest = len(missing) - server.MISSING_UUID_WARNINGS_SHOWN
    summary = {"message": f"… and {rest} more elements lack UUIDs; run `swcraft uuid assign`", "path": ""}
    assert reply["success"] is True, reply
    assert [entry for entry in reply["warnings"] if entry in others] == others
    assert [entry for entry in reply["warnings"] if entry not in others] == [*shown, summary]


@pytest.mark.parametrize("tool", ["validate", "build"])
def test_at_the_bound_every_warning_is_shown(tmp_path: Path, tool: str) -> None:
    probe = _uuid_less_model(tmp_path / "probe", 0)
    bound = server.MISSING_UUID_WARNINGS_SHOWN
    findings = _uuid_less_model(tmp_path, bound - sum(1 for finding in probe if finding.rule == MISSING))
    assert sum(1 for finding in findings if finding.rule == MISSING) == bound

    reply = getattr(server, tool)()

    assert reply["warnings"] == [{"message": finding.message, "path": ""} for finding in findings]


def test_the_bound_names_a_warning_rule() -> None:
    assert MISSING in validator.WARNING_RULES
