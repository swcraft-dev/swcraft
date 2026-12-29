"""Claude Code's tool tables and the judgment of its calls and writes."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from swcraft_tools import tilde_paths
from swcraft_tools.copilot_guard.shared import (
    FIX_THE_MANIFEST_BY_HAND,
    Decision,
    GuardedProject,
    ReadRule,
    decide_read_or_search,
    first_denial,
    handoff_directory,
    handoff_reason,
    handoff_unknown_reason,
    holds_handoff,
    home_directory,
    home_reason,
    is_judged,
    model_path_decision,
    model_subject,
    payload_directory,
    read_rule,
    resolve,
    search_roots,
    tilde_readings,
    unreadable_manifest_reason,
    written_paths,
)
from swcraft_tools.copilot_guard.shell import (
    SHELL_WORDS_HAVE_DRIVES,
    decide_shell,
    guard_folder_reason,
    guard_input_ancestors,
    guard_input_reason,
    guard_inputs,
    in_links_store,
    lexical,
    links_store_paths,
    links_store_reason,
    model_ancestors,
    model_folder_reason,
    unjudged_reason,
)
from swcraft_tools.project import (
    SwcraftProject,
    path_contains,
    paths_overlap,
    project_relative_name,
)

#: Claude Code's file-writing tools, judged by every path under :data:`CLAUDE_WRITE_PATH_KEYS`. Matched casefolded.
CLAUDE_WRITE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})

#: Where a Claude write tool's path arrives: ``file_path`` (``Edit``, ``Write``, ``MultiEdit``) and
#: ``notebook_path`` (``NotebookEdit``).
CLAUDE_WRITE_PATH_KEYS = ("file_path", "notebook_path")

#: The tools judged as a shell command under ``--host claude``, by the Codex shell judge, on ``tool_input.command``:
#: ``Bash``, and ``Monitor``, which runs its script in Bash's shell (one watching a WebSocket carries no
#: ``command`` and is denied unjudged). Matched casefolded.
CLAUDE_SHELL_TOOLS = frozenset({"Bash", "Monitor"})

#: The tools denied whatever they carry in a guarded project: Claude Code's Windows shell tool, whose text is
#: PowerShell, which the shell judge does not read. Matched casefolded.
CLAUDE_DENIED_TOOLS = frozenset({"PowerShell"})

_CLAUDE_WRITE_FOLDED = frozenset(tool.casefold() for tool in CLAUDE_WRITE_TOOLS)
_CLAUDE_DENIED_FOLDED = frozenset(tool.casefold() for tool in CLAUDE_DENIED_TOOLS)

#: Every tool name the Claude Code dialect judges beyond the read and search tables, casefolded (a judged tool that
#: is neither a write nor a denied one is a shell tool).
_CLAUDE_JUDGED_FOLDED = _CLAUDE_WRITE_FOLDED | _CLAUDE_DENIED_FOLDED | {tool.casefold() for tool in CLAUDE_SHELL_TOOLS}


def is_claude_judged(tool: str) -> bool:
    """Whether *tool* is judged under ``--host claude``: a read or search tool, a write, shell or denied tool."""
    return is_judged(tool) or tool.casefold() in _CLAUDE_JUDGED_FOLDED


def decide_claude_call(
    tool: str,
    arguments: Mapping[str, object] | None,
    payload: Mapping[str, object],
    working_directory: Path,
    guarded: GuardedProject,
) -> Decision:
    """The Claude Code answer to one judged call (``docs/guide/model-guard.md``, *Under Claude Code*)."""
    if not guarded.present:
        return Decision(allow=True)
    folded = tool.casefold()
    if folded in _CLAUDE_DENIED_FOLDED:
        return Decision(allow=False, reason=_powershell_reason())
    directory = payload_directory(payload, working_directory)
    if is_judged(tool):
        rule = read_rule(tool)
        keys = rule.path_keys + rule.glob_keys
        readings = [arguments] if arguments is None else tilde_readings(arguments, keys, glob_keys=rule.glob_keys)
        if readings is None:
            if guarded.project is None:
                return Decision(allow=False, reason=unreadable_manifest_reason(guarded))
            return Decision(allow=False, reason=tilde_paths.tilde_reason())
        for reading in readings:
            decision = decide_read_or_search(rule, reading, payload, working_directory, guarded)
            if not decision.allow and guarded.project is None:
                reason = (decision.reason or "").rstrip(".")
                return Decision(allow=False, reason=f"{reason}; {FIX_THE_MANIFEST_BY_HAND}.")
            if decision.allow and guarded.project is not None and reading is not None:
                decision = decide_handoff_read(rule, reading, directory)
            if not decision.allow:
                return decision
        return Decision(allow=True)
    is_write = folded in _CLAUDE_WRITE_FOLDED
    if guarded.project is None:
        # No edit or command is allowed, ``swcraft.yaml``'s own included: the user fixes it.
        return Decision(allow=False, reason=unreadable_manifest_reason(guarded))
    project = guarded.project
    if arguments is None:
        return Decision(allow=False, reason=_claude_unjudged_reason(project, is_write))
    given = arguments
    protected = guard_inputs(guarded.manifest)
    if protected is None:
        return Decision(allow=False, reason=guard_folder_reason())
    handoff, home = handoff_directory(), home_directory()
    if handoff is None or home is None:
        return Decision(allow=False, reason=handoff_unknown_reason())
    if is_write:
        readings = tilde_readings(given, CLAUDE_WRITE_PATH_KEYS)
        if readings is None:
            return Decision(allow=False, reason=tilde_paths.tilde_reason())
        scope = WriteScope(directory, project, protected, handoff, home=home)
        return first_denial(decide_claude_write(reading, scope) for reading in readings)
    return decide_shell(
        given.get("command"),
        None,
        directory,
        project,
        protected,
        handoff=handoff,
        msys=SHELL_WORDS_HAVE_DRIVES,
        home=home,
    )


def decide_handoff_read(rule: ReadRule, arguments: Mapping[str, object], directory: Path) -> Decision:
    """A read or search the Copilot rules allowed, judged against the hand-off directory.

    A read path inside it, or a search root that overlaps it (at it, inside it, or above it), is denied."""
    handoff = handoff_directory()
    if handoff is None:
        return Decision(allow=False, reason=handoff_unknown_reason())
    written = written_paths(arguments, rule.path_keys)
    targets = [None if path is None else resolve(directory, path) for path in written]
    if rule.is_read:
        hit = any(target is not None and path_contains(handoff.casefold(), target.casefold()) for target in targets)
    else:
        roots = search_roots(targets, rule.glob_keys, arguments, directory, rule.narrow)
        hit = any(root is not None and paths_overlap(handoff, root) for root in roots)
    return Decision(allow=False, reason=handoff_reason()) if hit else Decision(allow=True)


@dataclass(frozen=True)
class WriteScope:
    """Where a write is judged (:func:`decide_claude_write`): the call's directory and the guarded project.

    *protected* are the project's guard inputs, *handoff* the resolved hand-off directory and *home*, when given, a
    directory a write may not reach either.
    """

    directory: Path
    project: SwcraftProject
    protected: tuple[str, ...]
    handoff: str
    home: str | None = None


@dataclass(frozen=True, kw_only=True)
class _WriteTargets:
    """What one write's paths are judged against, resolved once per :func:`decide_claude_write` call."""

    scope: WriteScope
    deletes: bool
    base: str
    model_root: str
    project_root: str
    ancestors: frozenset[str]
    model_folders: frozenset[str]
    store: tuple[str, ...]


def decide_claude_write(
    arguments: Mapping[str, object],
    scope: WriteScope,
    keys: tuple[str, ...] = CLAUDE_WRITE_PATH_KEYS,
    *,
    deletes: bool = False,
) -> Decision:
    """Deny a write that reaches the model, a guard input, a folder holding either or the hand-off directory.

    Denied when any path under *keys* resolves into ``model_root``, onto a guard input or a folder strictly between the
    project directory and one (resolved or as named), onto such a folder of the model root (:func:`model_ancestors`),
    into the links store (:func:`links_store_paths`) or into the hand-off directory, or cannot be judged; a write
    naming no path is denied too. With *deletes* (Kiro's ``delete_file``) a path that is the project directory or a
    folder holding it or the model root, or a folder holding the hand-off directory (no filesystem root), is denied as
    well. With *scope*'s home, a path in it, and under
    *deletes* a folder holding it (no filesystem root), is denied; the hand-off reason comes first. Last,
    :func:`model_path_decision` judges each path.
    """
    written = written_paths(arguments, keys)
    base = resolve(scope.directory, ".")
    project = scope.project
    if not written or base is None:
        return Decision(allow=False, reason=_claude_unjudged_reason(project, True))
    model_root = project.resolved_model_root.casefold()
    project_root = project.resolved_project_root.casefold()
    ancestors = guard_input_ancestors(scope.protected, project.resolved_project_root)
    model_folders = model_ancestors(project)
    targets = _WriteTargets(
        scope=scope,
        deletes=deletes,
        base=base,
        model_root=model_root,
        project_root=project_root,
        ancestors=ancestors,
        model_folders=model_folders,
        store=links_store_paths(project),
    )
    for path in written:
        if (denial := _claude_path_denial(path, targets)) is not None:
            return denial
    return model_path_decision(project, scope.directory, written)


def _claude_path_denial(path: str | None, targets: _WriteTargets) -> Decision | None:
    """The denial of one written *path*, or ``None`` when only :func:`model_path_decision` is left to judge it."""
    project = targets.scope.project
    resolved = None if path is None else resolve(targets.scope.directory, path)
    if path is None or resolved is None:
        return Decision(allow=False, reason=_claude_unjudged_reason(project, True))
    folded = resolved.casefold()
    if path_contains(targets.model_root, folded):
        name = project_relative_name(project, resolved) or "the model directory"
        return Decision(allow=False, reason=_claude_model_write_reason(project, name))
    forms = (folded, lexical(targets.base, path).casefold())
    if (denial := _claude_project_form_denial(forms, targets)) is not None:
        return denial
    if in_links_store(targets.store, forms):
        return Decision(allow=False, reason=links_store_reason("edit"))
    return _claude_outside_form_denial(forms, targets)


def _claude_project_form_denial(forms: tuple[str, str], targets: _WriteTargets) -> Decision | None:
    """The guard-input or model-folder denial of one path's *forms* (resolved, as named), or ``None``."""
    scope, deletes, project_root, model_root = targets.scope, targets.deletes, targets.project_root, targets.model_root
    if any(path_contains(target.casefold(), form) for target in scope.protected for form in forms) or any(
        form in targets.ancestors for form in forms
    ):
        return Decision(allow=False, reason=guard_input_reason("edit"))
    if any(form in targets.model_folders for form in forms) or (
        deletes and any(path_contains(form, project_root) or path_contains(form, model_root) for form in forms)
    ):
        return Decision(allow=False, reason=model_folder_reason(scope.project, "edit"))
    return None


def _claude_outside_form_denial(forms: tuple[str, str], targets: _WriteTargets) -> Decision | None:
    """The hand-off or home denial of one path's *forms* (resolved, as named), or ``None``."""
    handoff, home, deletes = targets.scope.handoff, targets.scope.home, targets.deletes
    if any(path_contains(handoff.casefold(), form) for form in forms) or (
        deletes and any(holds_handoff(form, handoff) for form in forms)
    ):
        return Decision(allow=False, reason=handoff_reason())
    if home is not None and (
        any(path_contains(home.casefold(), form) for form in forms)
        or (deletes and any(holds_handoff(form, home) for form in forms))
    ):
        return Decision(allow=False, reason=home_reason())
    return None


def _powershell_reason() -> str:
    """The denial of Claude Code's ``PowerShell`` tool in a guarded project, whatever it runs."""
    return (
        "SWCraft: in this project the PowerShell tool is refused: the model guard reads bash, not PowerShell, so "
        "what this command touches cannot be judged. Use the Bash tool, or the SWCraft tools for the model."
    )


def _claude_model_write_reason(project: SwcraftProject, name: str) -> str:
    """The denial of a Claude Code edit that writes *name*, a path in the model directory."""
    return (
        f"SWCraft: in this project {model_subject(project)} is changed through the SWCraft tools, whose "
        f"changes the panel reviews; this edit writes `{name}` there. Use the SWCraft MCP tool "
        "`change_set` instead."
    )


def _claude_unjudged_reason(project: SwcraftProject, is_write: bool) -> str:
    """The denial of a Claude Code edit or command the guard cannot read, so cannot judge (fail closed)."""
    if is_write:
        return (
            f"SWCraft: in this project {model_subject(project)} is changed through the SWCraft tools, whose changes "
            "the panel reviews; this edit names no path the guard can read, so what it writes cannot be judged. Use "
            "the SWCraft MCP tool `change_set` for a model change."
        )
    return unjudged_reason(project, False)
