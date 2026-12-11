"""Kiro's tool tables, :class:`KiroTool` and the judgment of its calls, reads and fetches."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from swcraft_tools import kiro_paths, tilde_paths
from swcraft_tools.copilot_guard.claude import WriteScope, decide_claude_write, decide_handoff_read
from swcraft_tools.copilot_guard.shared import (
    FIX_THE_MANIFEST_BY_HAND,
    KIRO,
    Decision,
    GuardedProject,
    PathForms,
    ReadRule,
    decide_read_or_search,
    first_denial,
    handoff_directory,
    handoff_unknown_reason,
    home_directory,
    model_path_decision,
    model_subject,
    payload_directory,
    project_directories,
    resolve,
    tilde_readings,
    unreadable_manifest_reason,
    written_paths,
)
from swcraft_tools.copilot_guard.shell import SHELL_WORDS_HAVE_DRIVES, decide_shell, guard_folder_reason, guard_inputs
from swcraft_tools.guarantee import required_instance
from swcraft_tools.project import SwcraftProject


@dataclass(frozen=True)
class KiroTool:
    """One Kiro tool the dialect judges: its *kind* and its closed argument schema.

    Every key a call carries must be one of these, whatever its value; a path or glob key holds a string or null;
    *context_file_keys* hold a list of context-file objects or null, each file's ``path`` judged as a read; the other
    keys are never read as paths. *deletes* marks a write tool that only removes (``delete_file``)."""

    kind: str
    path_keys: tuple[str, ...] = ()
    glob_keys: tuple[str, ...] = ()
    other_keys: tuple[str, ...] = ()
    context_file_keys: tuple[str, ...] = ()
    deletes: bool = False


#: The kinds of :class:`KiroTool`: a one-file read, a directory listing (a read at one level, a search deeper), a
#: search, the ``code`` tool (a search on its paths, a closed set of operations), a write, a shell command, a
#: sub-agent (its context files read), a web fetch (an ``http``/``https`` URL only), and a tool denied whatever it
#: carries.
_KIRO_READ, _KIRO_LIST, _KIRO_SEARCH, _KIRO_CODE = "read", "list", "search", "code"
_KIRO_WRITE, _KIRO_SHELL, _KIRO_SUBAGENT, _KIRO_DENIED = "write", "shell", "subagent", "denied"
_KIRO_FETCH = "fetch"

#: The tools the Kiro dialect judges, by Kiro's tool ID, each with what observed it. "Captured" is a captured hook
#: payload (kiro-cli 3.1.0, KAS 0.66.91): Kiro sends every declared argument, an absent one as null. Matched
#: casefolded.
KIRO_JUDGED_TOOLS: dict[str, KiroTool] = {
    # Captured: {path, offset, limit}, the path relative or absolute.
    "read_file": KiroTool(_KIRO_READ, path_keys=("path",), other_keys=("offset", "limit")),
    # Captured: {path, explanation, depth}; 3.1.0 lists one level whatever the depth.
    "list_directory": KiroTool(_KIRO_LIST, path_keys=("path",), other_keys=("explanation", "depth")),
    # Captured: no root key; ``includePattern`` a glob, ``excludePattern`` an exclusion, never a root.
    "grep_search": KiroTool(
        _KIRO_SEARCH,
        glob_keys=("includePattern",),
        other_keys=("query", "caseSensitive", "excludePattern", "explanation"),
    ),
    # Captured: no root key and no include glob; ``query`` is a substring of a path, over the whole workspace.
    "file_search": KiroTool(_KIRO_SEARCH, other_keys=("explanation", "query", "excludePattern", "includeIgnoredFiles")),
    # Captured (``search_symbols``): its paths ``path`` and ``file_path``; its operations KAS 0.66.91's enum.
    "code": KiroTool(
        _KIRO_CODE,
        path_keys=("path", "file_path"),
        other_keys=(
            "operation",
            "symbol_name",
            "symbols",
            "symbol_type",
            "limit",
            "exact_match",
            "language",
            "include_source",
            "top_level_only",
            "pattern",
            "replacement",
            "row",
            "column",
            "new_name",
            "trigger_character",
            "tab_size",
            "insert_spaces",
        ),
    ),
    # Captured: {path, text}.
    "fs_write": KiroTool(_KIRO_WRITE, path_keys=("path",), other_keys=("text",)),
    # Captured: {path, text}.
    "fs_append": KiroTool(_KIRO_WRITE, path_keys=("path",), other_keys=("text",)),
    # Captured: {path, oldStr, newStr, replace_all}.
    "str_replace": KiroTool(_KIRO_WRITE, path_keys=("path",), other_keys=("oldStr", "newStr", "replace_all")),
    # Captured: {explanation, targetFile} -- its path under ``targetFile``, not ``path``.
    "delete_file": KiroTool(_KIRO_WRITE, path_keys=("targetFile",), other_keys=("explanation",), deletes=True),
    # Captured: {command, description, cwd, run_in_background, timeout}; ``cwd`` absolute, the project.
    "execute_bash": KiroTool(_KIRO_SHELL, other_keys=("command", "description", "cwd", "run_in_background", "timeout")),
    # Captured: {name, prompt, explanation, preset, contextFiles, specTask}; a context file {path, startLine,
    # endLine} (KAS's schema), read into the sub-agent by Kiro itself, so each path is judged as a read.
    "invoke_sub_agent": KiroTool(
        _KIRO_SUBAGENT,
        other_keys=("name", "prompt", "explanation", "preset", "specTask"),
        context_file_keys=("contextFiles",),
    ),
    # Not captured; KAS 0.66.91's schema (``web_fetch``): {url, mode, searchPhrase}. Whether it reads a ``file:``
    # URL was not checked, so only an ``http``/``https`` URL is allowed (:func:`_decide_kiro_fetch`).
    "web_fetch": KiroTool(_KIRO_FETCH, other_keys=("url", "mode", "searchPhrase")),
    # Not captured; KAS 0.66.91: starts a command as a background process or stops one -- a second shell the guard
    # does not judge; ``execute_bash`` with ``run_in_background`` is the judged way.
    "control_bash_process": KiroTool(_KIRO_DENIED),
    "control_pwsh_process": KiroTool(_KIRO_DENIED),
    # The V3 catalog's Windows shell (https://kiro.dev/docs/tools/): PowerShell, which the shell judge does not read.
    "execute_pwsh": KiroTool(_KIRO_DENIED),
    # The V2 engine's Windows shell (the hooks migration page): cmd, which the shell judge does not read.
    "execute_cmd": KiroTool(_KIRO_DENIED),
    # The V2 engine's file read: paths nested in ``operations[]``; no V2 payload was captured, so it is denied. V2's
    # ``fs_write`` shares V3's name and carries ``command``/``file_text``, which V3's schema refuses.
    "fs_read": KiroTool(_KIRO_DENIED),
}

_KIRO_JUDGED_FOLDED = {tool.casefold(): spec for tool, spec in KIRO_JUDGED_TOOLS.items()}

_KIRO_WINDOWS_SHELLS = frozenset({"execute_pwsh", "execute_cmd"})

_KIRO_PROCESS_STARTERS = frozenset({"control_bash_process", "control_pwsh_process"})

#: The URL schemes ``web_fetch`` is allowed with, matched casefolded at the URL's start.
_KIRO_FETCH_SCHEMES = ("http://", "https://")

#: The ``code`` operations allowed, judged as a search on the call's paths: the operations of KAS 0.66.91's enum
#: that change no file. ``rename_symbol``, ``format_code`` and ``pattern_rewrite`` edit files beyond the path they
#: name and are denied, as is an operation this release does not know.
KIRO_CODE_OPERATIONS = frozenset(
    {
        "search_symbols",
        "lookup_symbols",
        "get_document_symbols",
        "generate_codebase_overview",
        "search_codebase_map",
        "pattern_search",
        "goto_definition",
        "find_references",
        "hover",
        "completion",
        "diagnostics",
    }
)

#: A context file's keys (KAS 0.66.91's ``contextFiles`` schema): any other key makes the call unjudgeable.
_KIRO_CONTEXT_FILE_KEYS = frozenset({"path", "startLine", "endLine"})

#: The built-in tools that touch no file, allowed by name -- exactly, never casefolded: ``tool_load`` (captured;
#: loads a deferred MCP tool), ``web_search`` and ``remote_web_search`` (the V3 catalog, tag ``web``),
#: ``introspect`` (answers from Kiro's documentation), ``report_progress`` and ``update_session_information`` (KAS:
#: a message, a session label), ``switch_to_execution`` (KAS: hands a plan to execution), ``user_input`` (KAS: asks
#: the user), ``tool_search`` (finds MCP tools), and ``get_process_output`` and ``list_processes`` (KAS 0.66.91:
#: ``{terminalId, lines}`` and ``{}``, no file named). Every other tool not in :data:`KIRO_JUDGED_TOOLS` and not an
#: MCP tool is denied in a guarded project: Kiro updates itself, and a renamed or new file tool must not pass
#: unjudged.
KIRO_ALLOWED_TOOLS = frozenset(
    {
        "tool_load",
        "get_process_output",
        "list_processes",
        "web_search",
        "remote_web_search",
        "introspect",
        "report_progress",
        "update_session_information",
        "switch_to_execution",
        "user_input",
        "tool_search",
    }
)

#: The prefix of every MCP server's tool as Kiro's hook sees it, ``mcp_<server>_<tool>`` (captured): allowed,
#: SWCraft's own and another server's alike -- another server's file tools are not reached.
KIRO_MCP_PREFIX = "mcp_"

_KIRO_SEARCH_REMEDY = (
    "Narrow it to a folder outside the model -- for a text search an include pattern such as `notes/**` -- or use "
    "the SWCraft tools."
)

#: A tool name a reason may quote: a Kiro tool ID's characters, at most 64 of them, no path separator.
_QUOTABLE_TOOL = re.compile(r"[A-Za-z0-9_.:@-]{1,64}")


def _kiro_allowed(tool: str) -> bool:
    """Whether *tool* is allowed by name under Kiro: one of :data:`KIRO_ALLOWED_TOOLS`, or an MCP tool."""
    return tool in KIRO_ALLOWED_TOOLS or (tool.startswith(KIRO_MCP_PREFIX) and len(tool) > len(KIRO_MCP_PREFIX))


def is_kiro_judged(tool: str) -> bool:
    """Whether *tool* is the Kiro dialect's to judge: every tool but the ones allowed by name."""
    return not _kiro_allowed(tool)


def _kiro_arguments_judgeable(spec: KiroTool, arguments: Mapping[str, object]) -> bool:
    """Whether *arguments* keep to *spec*'s closed schema.

    Every key declared, whatever its value's type; a path or glob key a string or null, a glob one a single pattern
    (:func:`_kiro_single_glob`); a context-file key null or a list of context-file objects, each holding only
    :data:`_KIRO_CONTEXT_FILE_KEYS` and a non-empty string ``path``."""
    declared = {*spec.path_keys, *spec.glob_keys, *spec.other_keys, *spec.context_file_keys}
    for key, value in arguments.items():
        if key not in declared:
            return False
        if (key in spec.path_keys or key in spec.glob_keys) and value is not None and not isinstance(value, str):
            return False
        if key in spec.glob_keys and isinstance(value, str) and not _kiro_single_glob(value):
            return False
        if key in spec.context_file_keys and value is not None:
            if not isinstance(value, list):
                return False
            for member in value:
                if not isinstance(member, dict) or set(member) - _KIRO_CONTEXT_FILE_KEYS:
                    return False
                if not isinstance(member.get("path"), str) or not member["path"]:
                    return False
    return True


def _kiro_single_glob(pattern: str) -> bool:
    """Whether *pattern* is one glob the roots can be read from.

    No whitespace anywhere and no ``,`` outside a brace group (``notes/**,arch/**`` is a list of patterns). A brace left
    unbalanced counts as no group."""
    depth = 0
    for character in pattern:
        if character.isspace():
            return False
        if character == "{":
            depth += 1
        elif character == "}" and depth:
            depth -= 1
        elif character == "," and not depth:
            return False
    return True


def decide_kiro_call(
    tool: object,
    arguments: Mapping[str, object] | None,
    payload: Mapping[str, object],
    working_directory: Path,
    guarded: GuardedProject,
) -> Decision:
    """The Kiro answer to one call, judged against both anchors.

    The rule is ``docs/guide/model-guard.md``, *Under Kiro*. The anchors are the payload's ``cwd`` and the guarded
    project's own directory, a denial from either winning. The second judgement is skipped when the two are one folder.
    """
    decision = _decide_kiro_call_at(tool, arguments, payload, working_directory, guarded)
    if not decision.allow or guarded.manifest is None:
        return decision
    anchor = resolve(guarded.manifest.parent, ".")
    if anchor is None or anchor == resolve(payload_directory(payload, working_directory), "."):
        return decision
    return _decide_kiro_call_at(tool, arguments, {**payload, "cwd": anchor}, working_directory, guarded)


def _decide_kiro_call_at(
    tool: object,
    arguments: Mapping[str, object] | None,
    payload: Mapping[str, object],
    working_directory: Path,
    guarded: GuardedProject,
) -> Decision:
    """:func:`decide_kiro_call` against the one anchor the payload's ``cwd`` names.

    In a guarded project a tool that cannot be named, an unknown tool and a denied one are refused; a tabled tool's
    arguments must keep to its closed schema; then the read, search, write, shell or fetch rule of its kind."""
    if not guarded.present:
        return Decision(allow=True)
    if not isinstance(tool, str):
        return Decision(allow=False, reason=_kiro_unnamed_reason())
    if _kiro_allowed(tool):
        return Decision(allow=True)
    spec = _KIRO_JUDGED_FOLDED.get(tool.casefold())
    if spec is None:
        return Decision(allow=False, reason=_kiro_unknown_reason(tool))
    if spec.kind == _KIRO_DENIED:
        return Decision(allow=False, reason=_kiro_denied_reason(tool))
    project = guarded.project
    if arguments is None or not _kiro_arguments_judgeable(spec, arguments):
        return _kiro_unjudged_decision(guarded)
    if spec.kind == _KIRO_FETCH:
        # Under an unreadable manifest every judged call is denied, an http(s) fetch included (fail closed).
        if project is None:
            return Decision(allow=False, reason=unreadable_manifest_reason(guarded))
        return _decide_kiro_fetch(arguments)
    tilde_keys = spec.path_keys + spec.glob_keys + (("cwd",) if spec.kind == _KIRO_SHELL else ())
    directory = str(payload_directory(payload, working_directory).absolute())
    forms = _kiro_forms(spec, _kiro_folder_names(payload, working_directory, guarded), directory)
    readings = tilde_readings(arguments, tilde_keys, spec.context_file_keys, forms, spec.glob_keys)
    if readings is None:
        return (
            _kiro_unjudged_decision(guarded)
            if project is None
            else Decision(allow=False, reason=tilde_paths.tilde_reason())
        )
    return first_denial(
        _decide_kiro_reading(spec, reading, payload, working_directory, guarded) for reading in readings
    )


def _kiro_folder_names(
    payload: Mapping[str, object], working_directory: Path, guarded: GuardedProject
) -> frozenset[str]:
    """The workspace folder names the guard knows, casefolded.

    The project directory's and the payload ``cwd``'s, each by its name **as given** (Kiro compares the basename with no
    realpath) **and** by its resolved name. A root gives none. Kiro's other workspace folders never reach the hook."""
    folders = [payload_directory(payload, working_directory)]
    if guarded.manifest is not None:
        folders.append(guarded.manifest.parent)
    names = [name for folder in folders for name in (folder.name, Path(resolve(folder, ".") or folder).name)]
    return frozenset(name.casefold() for name in names if name)


def _kiro_forms(spec: KiroTool, names: frozenset[str], directory: str) -> PathForms:
    """Every reading Kiro's tool service may give one written path of a *spec* call, the literal one first.

    The readings are ``docs/guide/model-guard.md``, *The paths Kiro reads more ways*; ``None`` for a ``~name`` form."""

    def steps(path: str) -> tuple[str, ...]:
        dotted = kiro_paths.dotted_reading(path, directory)
        return kiro_paths.uri_drive_reading(path) + (() if dotted is None else (dotted,))

    def forms(key: str | None, value: str) -> tuple[str, ...] | None:
        fallback = kiro_paths.context_fallback(value) if key is None else None
        if key is not None and spec.kind == _KIRO_READ and key in spec.path_keys:
            fallback = kiro_paths.read_fallback(value)
        written = [value] + ([] if fallback is None else [fallback])
        named = [name for path in written for name in kiro_paths.workspace_folder_readings(path, names)]
        readings = tilde_paths.tilde_forms(value)
        return None if readings is None else tilde_paths.derived_closure(readings, written[1:] + named, steps)

    return forms


def _decide_kiro_reading(
    spec: KiroTool,
    arguments: Mapping[str, object],
    payload: Mapping[str, object],
    working_directory: Path,
    guarded: GuardedProject,
) -> Decision:
    """:func:`_decide_kiro_call_at`'s rule of *spec*'s kind for one reading of the call's arguments.

    The kind is read, search, write or shell."""
    project = guarded.project
    directory = payload_directory(payload, working_directory)
    if spec.kind not in (_KIRO_WRITE, _KIRO_SHELL):
        return _decide_kiro_read(spec, arguments, payload, working_directory, guarded, directory)
    if project is None:
        return Decision(allow=False, reason=unreadable_manifest_reason(guarded))
    protected = guard_inputs(guarded.manifest)
    if protected is None:
        return Decision(allow=False, reason=guard_folder_reason())
    handoff, home = handoff_directory(), home_directory()
    if handoff is None or home is None:
        return Decision(allow=False, reason=handoff_unknown_reason())
    if spec.kind == _KIRO_WRITE:
        return decide_claude_write(
            arguments,
            WriteScope(directory, project, protected, handoff, home=home),
            spec.path_keys,
            deletes=spec.deletes,
        )
    # ``cwd`` follows Codex's ``workdir`` rule: null is the payload's ``cwd``; one in the model denies.
    decision = decide_shell(
        arguments.get("command"),
        arguments.get("cwd"),
        directory,
        project,
        protected,
        handoff=handoff,
        msys=SHELL_WORDS_HAVE_DRIVES,
        home=home,
    )
    return decision if not decision.allow else model_path_decision(project, directory, [arguments.get("cwd")])


def _decide_kiro_read(
    spec: KiroTool,
    arguments: Mapping[str, object],
    payload: Mapping[str, object],
    working_directory: Path,
    guarded: GuardedProject,
    directory: Path,
) -> Decision:
    """A Kiro read, listing, search, ``code`` or sub-agent call.

    Copilot's rule with the search rooted at its include pattern, then the hand-off rule; a read naming no path is
    denied, and under an unreadable manifest the reason asks for the fix by hand."""
    project = guarded.project
    path_keys, glob_keys, given = spec.path_keys, spec.glob_keys, arguments
    if spec.kind == _KIRO_CODE:
        operation = arguments.get("operation")
        if not isinstance(operation, str) or operation not in KIRO_CODE_OPERATIONS:
            return Decision(allow=False, reason=_kiro_code_reason(operation))
        is_read = False
    elif spec.kind == _KIRO_LIST:
        depth = arguments.get("depth")
        if depth is not None and (isinstance(depth, bool) or not isinstance(depth, int)):
            return _kiro_unjudged_decision(guarded)
        is_read = depth is None or depth == 1  # one level: a read; deeper: a search
    elif spec.kind == _KIRO_SUBAGENT:
        files = [
            member
            for key in spec.context_file_keys
            for member in required_instance(arguments.get(key) or [], list, "_kiro_arguments_judgeable admits a list")
        ]
        if not files:
            if project is None:
                return Decision(allow=False, reason=unreadable_manifest_reason(guarded))
            return Decision(allow=True)
        path_keys, glob_keys, given = ("path",), (), {"path": [member["path"] for member in files]}
        is_read = True
    else:
        is_read = spec.kind == _KIRO_READ
    if is_read and not written_paths(given, path_keys):
        return _kiro_unjudged_decision(guarded)
    rule = ReadRule(
        is_read=is_read, path_keys=path_keys, glob_keys=glob_keys, narrow=True, search_remedy=_KIRO_SEARCH_REMEDY
    )
    decision = decide_read_or_search(rule, given, payload, working_directory, guarded)
    if not decision.allow and project is None:
        return Decision(allow=False, reason=f"{(decision.reason or '').rstrip('.')}; {FIX_THE_MANIFEST_BY_HAND}.")
    if not decision.allow or project is None:
        return decision
    return decide_handoff_read(rule, given, directory)


def _decide_kiro_fetch(arguments: Mapping[str, object]) -> Decision:
    """``web_fetch``: allowed only with an ``http`` or ``https`` URL.

    Allowed when its ``url`` is a string opening with ``http://`` or ``https://`` (casefolded), denied otherwise in a
    guarded project -- a ``file:`` URL, another scheme, a URL with leading blanks, or none -- because whether Kiro's
    fetch reads a local file was not checked."""
    url = arguments.get("url")
    if isinstance(url, str) and url.casefold().startswith(_KIRO_FETCH_SCHEMES):
        return Decision(allow=True)
    return Decision(
        allow=False,
        reason=(
            "SWCraft: in this project web_fetch is allowed for an http:// or https:// URL only: what another URL "
            "reads cannot be judged, so this call is refused. Read a project file with read_file, or the model "
            "through the SWCraft tools."
        ),
    )


def kiro_malformed_decision() -> Decision:
    """Kiro's answer to a payload that is not a JSON object.

    Denied whenever the hook's working directory is in a guarded project or that cannot be ruled out, allowed when it is
    determinably in none."""
    try:
        present = bool(project_directories(KIRO, Path.cwd()))
    except Exception:  # noqa: BLE001 -- hook: what cannot be ruled out is denied
        present = True
    return Decision(allow=False, reason=_kiro_unnamed_reason()) if present else Decision(allow=True)


def _kiro_quoted(name: object, template: str, fallback: str) -> str:
    """*name* quoted into *template* (``{}`` its place) for a reason, or *fallback*.

    *name* is quoted when it is a string that looks like a tool ID (:data:`_QUOTABLE_TOOL`); a name that does not is
    never echoed."""
    return template.format(name) if isinstance(name, str) and _QUOTABLE_TOOL.fullmatch(name) else fallback


def _kiro_tool_name(tool: str) -> str:
    """*tool* quoted for a reason when it looks like a tool ID (:func:`_kiro_quoted`), else ``this tool``."""
    return _kiro_quoted(tool, "the tool `{}`", "this tool")


def _kiro_unnamed_reason() -> str:
    """The denial of a Kiro hook call the guard cannot read as one tool call."""
    return (
        "SWCraft: the model guard cannot read this hook call as a JSON object naming its tool, so in this project it "
        "is refused; use the SWCraft tools."
    )


def _kiro_unknown_reason(tool: str) -> str:
    """The denial of a tool this release's guard does not know, in a guarded project."""
    return (
        f"SWCraft: in this project {_kiro_tool_name(tool)} is not one this release's model guard knows, so what it "
        "touches cannot be judged and it is refused; use the SWCraft tools for the model, or a file tool the guard "
        "knows (read_file, fs_write, str_replace, execute_bash)."
    )


def _kiro_denied_reason(tool: str) -> str:
    """The denial of a Kiro tool refused whatever it carries.

    A Windows shell, a background-process starter, or a file tool of Kiro's V2 engine."""
    if tool.casefold() in _KIRO_PROCESS_STARTERS:
        return (
            f"SWCraft: in this project {_kiro_tool_name(tool)} is refused: the command it starts is not one the model "
            "guard judges. Use execute_bash with run_in_background, then get_process_output, or the SWCraft tools "
            "for the model."
        )
    if tool.casefold() in _KIRO_WINDOWS_SHELLS:
        return (
            f"SWCraft: in this project {_kiro_tool_name(tool)} is refused: the model guard reads bash, not PowerShell "
            "or cmd, so what this command touches cannot be judged. Use execute_bash, or the SWCraft tools for the "
            "model."
        )
    return (
        f"SWCraft: in this project {_kiro_tool_name(tool)} of Kiro's earlier engine is refused: the model guard "
        "cannot judge the paths it carries. Use read_file, fs_write or str_replace, or the SWCraft tools for the "
        "model."
    )


def _kiro_code_reason(operation: object) -> str:
    """The denial of a ``code`` call whose operation can change files, or is not one this release knows."""
    named = _kiro_quoted(operation, "the code tool's `{}` operation", "this code operation")
    return (
        f"SWCraft: in this project {named} is refused: it can change files beyond the path it names, or is not one "
        "the model guard knows, so what it touches cannot be judged. Use the SWCraft tools "
        "for the model, or str_replace on one file."
    )


def _kiro_unjudged_decision(guarded: GuardedProject) -> Decision:
    """The denial of a Kiro call whose arguments cannot be judged.

    The unreadable manifest's reason when the project's ``swcraft.yaml`` cannot be read, else
    :func:`_kiro_unjudged_reason`."""
    project = guarded.project
    reason = unreadable_manifest_reason(guarded) if project is None else _kiro_unjudged_reason(project)
    return Decision(allow=False, reason=reason)


def _kiro_unjudged_reason(project: SwcraftProject) -> str:
    """The denial of a tabled Kiro call whose arguments leave its closed schema, or name no path (fail closed)."""
    return (
        f"SWCraft: in this project {model_subject(project)} is read and changed through the SWCraft tools, whose "
        "changes the panel reviews; this call's arguments are not the ones the model guard knows for its tool (a key "
        "it does not know, a value of another type, or no path), so what it touches cannot be judged. Use the SWCraft "
        "tools for the model."
    )
