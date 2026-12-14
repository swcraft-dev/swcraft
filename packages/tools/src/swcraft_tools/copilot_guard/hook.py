"""The hook's entry: :func:`decide`, :func:`decide_all`, :func:`render` and :func:`run_hook`."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from swcraft_tools.copilot_guard.claude import decide_claude_call, is_claude_judged
from swcraft_tools.copilot_guard.kiro import decide_kiro_call, is_kiro_judged, kiro_malformed_decision
from swcraft_tools.copilot_guard.shared import (
    CLAUDE,
    CODEX,
    COPILOT,
    FALLBACK_REASON,
    KIRO,
    KIRO_ENVELOPE_REASON,
    Decision,
    GuardedProject,
    decide_call,
    guarded_projects,
    is_judged,
    kiro_envelope_malformed,
    kiro_reason_line,
    parse_payload,
    payload_directory,
    project_directories,
    tool_calls,
    tool_names,
)
from swcraft_tools.copilot_guard.shell import decide_codex_call, is_codex_judged
from swcraft_tools.toolchain_pin import toolchain_pin_problem


def decide(
    payload: Mapping[str, object], working_directory: Path, guarded: GuardedProject, host: str = COPILOT
) -> Decision:
    """The hook's answer to one tool call in *host*'s dialect (``docs/guide/model-guard.md`` states the rule).

    *working_directory* is the fallback for a payload without ``cwd``; *guarded*
    is one of :func:`guarded_projects` of the payload's directory. Each call
    :func:`tool_calls` reads from the payload is judged, and the first denial is
    the answer.
    """
    dialect = _JUDGED_BY_HOST[host]
    if host == KIRO and guarded.present and kiro_envelope_malformed(payload):
        return Decision(allow=False, reason=KIRO_ENVELOPE_REASON)
    for tool, arguments in tool_calls(payload):
        decision = None
        if dialect is not None:
            is_judged, judge = dialect
            # Under Kiro a tool that cannot be named is the dialect's to judge (fail closed); elsewhere Copilot's.
            if is_judged(tool) if isinstance(tool, str) else host == KIRO:
                decision = judge(tool, arguments, payload, working_directory, guarded)
        if decision is None:
            decision = decide_call(tool, arguments, payload, working_directory, guarded)
        if not decision.allow:
            return decision
    return Decision(allow=True)


def decide_all(
    payload: Mapping[str, object], working_directory: Path, projects: list[GuardedProject], host: str = COPILOT
) -> Decision:
    """:func:`decide` against each of *projects* (:func:`guarded_projects`), the first denial the answer."""
    for guarded in projects:
        decision = decide(payload, working_directory, guarded, host)
        if not decision.allow:
            return decision
    return Decision(allow=True)


def render(decision: Decision, host: str = COPILOT, folded: list[str] | None = None) -> str:
    """The decision as *host*'s hook reads it: ``{}`` to allow; to deny, the shape that host reads.

    Copilot's deny carries both decision shapes, top level and
    ``hookSpecificOutput``; Codex's and Claude Code's only ``hookSpecificOutput``,
    its reason never empty. Kiro reads no JSON: its allow is nothing at all, and
    its deny the one stderr line (:func:`kiro_reason_line`) with *folded* -- the
    unexpected failure's and the pin's notes -- folded into it; *folded* is
    Kiro's alone.
    """
    if host == KIRO:
        return "" if decision.allow else kiro_reason_line(decision.reason, folded)
    if decision.allow:
        return "{}"
    reason = decision.reason or ""
    if host in (CODEX, CLAUDE):
        return json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason or FALLBACK_REASON,
                }
            }
        )
    return json.dumps(
        {
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            },
        }
    )


#: The environment variable Copilot's runtime sets for a hook it runs.
COPILOT_RUNTIME_VARIABLE = "COPILOT_PROJECT_DIR"


def is_copilot_call(payload: Mapping[str, object]) -> bool:
    """Whether *payload*, handed to Claude Code's hook, is a call of Copilot's runtime and not of Claude Code.

    Copilot also runs the hook of ``.claude/settings.json``: with Claude Code's tool names but Copilot's arguments
    (``path``, a patch as text), which Claude Code's rules cannot read. All the signs must hold -- Copilot's
    ``timestamp`` a string, Claude Code's ``transcript_path`` and ``permission_mode`` absent,
    :data:`COPILOT_RUNTIME_VARIABLE` set -- so a doubtful call keeps Claude Code's stricter rules. The variable alone
    is no sign: Claude Code started from a terminal of Copilot's may inherit it."""
    return (
        isinstance(payload.get("timestamp"), str)
        and "transcript_path" not in payload
        and "permission_mode" not in payload
        and bool(os.environ.get(COPILOT_RUNTIME_VARIABLE))
    )


def run_hook(host: str = COPILOT) -> int:
    """``swcraft guard``'s whole run: read the payload from stdin, decide, answer in *host*'s dialect; the exit code.

    A call of Copilot's that reached Claude Code's hook (:func:`is_copilot_call`) is answered as Copilot's throughout.

    A process spawned with no stdin reads as no payload. A payload that is not a
    JSON object names no tool, so it is allowed with a note on stderr -- under
    Kiro it is denied when a project is guarded; JSON that cannot be parsed is an
    unexpected failure. A pin mismatch is the ``Warning:`` line on stderr and the
    decision stands. Anything unexpected is answered too, never with a traceback.

    The exit code is 0 for Copilot, Codex and Claude Code, a denial included, because their decision is on stdout.
    Under Kiro a denial is exit 2 with exactly one stderr line and nothing on stdout; an allow is exit 0 with
    nothing on stdout and the notes as their own stderr lines. Nothing here exits: the callers do.
    """
    payload: Mapping[str, object] | None = None
    directory: Path | None = None
    notes: list[str] = []
    folded: list[str] = []
    try:
        stream = getattr(sys.stdin, "buffer", None)
        payload = parse_payload(stream.read() if stream is not None else b"")
        if payload is None:
            decision = kiro_malformed_decision() if host == KIRO else Decision(allow=True)
            if decision.allow:
                notes.append("Note: the hook payload is not a JSON object, so no tool is named; allowed.")
        else:
            if host == CLAUDE and is_copilot_call(payload):
                host = COPILOT
            directory = payload_directory(payload, Path.cwd())
            projects = guarded_projects(directory, host)
            for guarded in projects:
                if guarded.project is not None and (problem := toolchain_pin_problem(guarded.project)) is not None:
                    notes.append(f"Warning: {problem}")
                    folded.append(f"Warning: {problem}")
            decision = decide_all(payload, directory, projects, host)
    except Exception as exc:  # noqa: BLE001 -- hook: the hook answers whatever happens; a traceback is not an answer
        decision, note = _unexpected(payload, directory, exc, host)
        notes.append(note)
        folded.append(f"the guard failed unexpectedly ({type(exc).__name__})")
    if host == KIRO and not decision.allow:
        print(render(decision, host, folded), file=sys.stderr)
        return 2
    for note in notes:
        print(note, file=sys.stderr)
    if host != KIRO:
        print(render(decision, host))
    return 0


def _unexpected(
    payload: Mapping[str, object] | None, directory: Path | None, exc: Exception, host: str = COPILOT
) -> tuple[Decision, str]:
    """The answer to a run that failed unexpectedly, and the stderr note naming the answer it gives."""
    decision = _unexpected_decision(payload, directory, host)
    judged = _UNEXPECTED_JUDGED[host][0]
    outcome = (
        f"this call is allowed: it is not {judged} in a SWCraft project"
        if decision.allow
        else f"this call is denied: {judged}, or a call whose tool cannot be named, in a SWCraft project"
    )
    return decision, f"Note: the guard failed unexpectedly ({type(exc).__name__}); {outcome}."


#: Per host, what an unexpected failure denies in a project, and the remedy its reason gives.
_UNEXPECTED_JUDGED = {
    COPILOT: ("a file read or search", "ask the SWCraft tools"),
    CODEX: ("a file read or search, an edit or a shell command", "use the SWCraft tools"),
    CLAUDE: ("a file read, search or edit, or a shell command", "use the SWCraft tools"),
    KIRO: ("a file read, search or edit, a shell command or a tool the guard does not know", "use the SWCraft tools"),
}


def _unexpected_decision(payload: Mapping[str, object] | None, directory: Path | None, host: str = COPILOT) -> Decision:
    """Deny a judged tool, or a tool that cannot be named, in a guarded project; allow the rest.

    The directory is the one the run found, else the payload's ``cwd``, else the process's working directory. Under
    Copilot the judged tools are the read and search tools, under Codex a patch or shell tool too, under Claude Code
    a write, shell or ``PowerShell`` tool too, and under Kiro every tool but :data:`KIRO_ALLOWED_TOOLS`'. Under Kiro
    a failure to find the projects cannot rule a project out, so it denies.
    """
    dialect = _JUDGED_BY_HOST[host]
    try:
        if directory is None:
            directory = payload_directory(payload, Path.cwd()) if payload is not None else Path.cwd()
        present = bool(project_directories(host, directory))
    except Exception:  # noqa: BLE001 -- hook: no directory can be named, so no project is known -- under Kiro, none ruled out
        if host != KIRO:
            return Decision(allow=True)
        present = True
    if not present:
        return Decision(allow=True)
    try:
        tools = tool_names(payload) if payload is not None else [None]
    except Exception:  # noqa: BLE001 -- hook: a tool that cannot be named is judged as a read
        tools = [None]
    if all(
        isinstance(tool, str) and not is_judged(tool) and not (dialect is not None and dialect[0](tool))
        for tool in tools
    ):
        return Decision(allow=True)
    judged, remedy = _UNEXPECTED_JUDGED[host]
    return Decision(
        allow=False,
        reason=(
            f"SWCraft: the model guard could not decide this call, so {judged} in this project is refused; {remedy}."
        ),
    )


#: Per host, the tools its own dialect judges and the function that judges them; ``None`` where every tool is
#: judged as under Copilot.
_JUDGED_BY_HOST: dict[str, tuple[Callable[[str], bool], Callable[..., Decision]] | None] = {
    COPILOT: None,
    CODEX: (is_codex_judged, decide_codex_call),
    CLAUDE: (is_claude_judged, decide_claude_call),
    KIRO: (is_kiro_judged, decide_kiro_call),
}
