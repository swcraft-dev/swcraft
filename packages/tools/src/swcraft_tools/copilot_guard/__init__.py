"""``swcraft guard``: the ``PreToolUse`` hook that keeps an assistant's file and shell tools off the model.

Copilot, Codex and Claude Code run ``swcraft guard [--host codex|claude]`` before every tool call, hand it one JSON
payload on stdin and read its decision from stdout; Kiro runs ``swcraft guard --host kiro`` and reads a denial from
the exit code and stderr. The hook file names the host (:data:`HOSTS`), with one exception: Copilot runs Claude Code's
hook file too, and :func:`is_copilot_call` tells its calls apart, which are then answered as Copilot's.

The decision is pure functions over the payload: :func:`decide` answers a :class:`Decision` for one project,
:func:`decide_all` for every project :func:`guarded_projects` finds, and :func:`render` spells it as the host
reads it. :func:`run_hook` is the command's whole run -- it reads stdin, checks the toolchain pin, prints and
returns the exit code -- and is the one function here that prints; nothing here exits.

Every rule, per host, and what each does not reach: the user guide's *The model guard's rules*
(``docs/guide/model-guard.md``), the public statement of this module's behaviour.

The package's modules, each importing only those before it: ``shared`` (the payload, the projects and the
readings every host uses), ``shell`` (Codex), ``claude``, ``kiro`` and ``hook`` (the dispatch and the run).
"""

from __future__ import annotations

from swcraft_tools.copilot_guard.claude import (
    CLAUDE_DENIED_TOOLS,
    CLAUDE_SHELL_TOOLS,
    CLAUDE_WRITE_PATH_KEYS,
    CLAUDE_WRITE_TOOLS,
)
from swcraft_tools.copilot_guard.hook import (
    COPILOT_RUNTIME_VARIABLE,
    decide,
    decide_all,
    is_copilot_call,
    render,
    run_hook,
)
from swcraft_tools.copilot_guard.kiro import (
    KIRO_ALLOWED_TOOLS,
    KIRO_CODE_OPERATIONS,
    KIRO_JUDGED_TOOLS,
    KIRO_MCP_PREFIX,
    KiroTool,
)
from swcraft_tools.copilot_guard.shared import (
    CLAUDE,
    CLAUDE_SETTINGS_FILES,
    CODEX,
    CODEX_HOOK_FILE,
    COPILOT,
    GLOB_PATH_KEYS,
    HOSTS,
    KIRO,
    KIRO_HOOKS_FOLDER,
    READ_PATH_KEYS,
    READ_TOOLS,
    SAVED_ANSWER_NAME,
    SEARCH_PATH_KEYS,
    SEARCH_TOOLS,
    Decision,
    GuardedProject,
    claude_project_directory,
    claude_session_project,
    codex_project_directory,
    directory_identity,
    distinct_directories,
    guarded_project,
    guarded_projects,
    is_saved_answer,
    kiro_project_directory,
    kiro_reason_line,
    manifest_present,
    parse_payload,
    payload_directory,
    read_project,
)
from swcraft_tools.copilot_guard.shell import CODEX_PATCH_TOOLS, CODEX_SHELL_TOOLS

__all__ = [
    "CLAUDE",
    "CLAUDE_DENIED_TOOLS",
    "CLAUDE_SETTINGS_FILES",
    "CLAUDE_SHELL_TOOLS",
    "CLAUDE_WRITE_PATH_KEYS",
    "CLAUDE_WRITE_TOOLS",
    "CODEX",
    "CODEX_HOOK_FILE",
    "CODEX_PATCH_TOOLS",
    "CODEX_SHELL_TOOLS",
    "COPILOT",
    "COPILOT_RUNTIME_VARIABLE",
    "Decision",
    "GLOB_PATH_KEYS",
    "GuardedProject",
    "HOSTS",
    "KIRO",
    "KIRO_ALLOWED_TOOLS",
    "KIRO_CODE_OPERATIONS",
    "KIRO_HOOKS_FOLDER",
    "KIRO_JUDGED_TOOLS",
    "KIRO_MCP_PREFIX",
    "KiroTool",
    "READ_PATH_KEYS",
    "READ_TOOLS",
    "SAVED_ANSWER_NAME",
    "SEARCH_PATH_KEYS",
    "SEARCH_TOOLS",
    "claude_project_directory",
    "claude_session_project",
    "codex_project_directory",
    "decide",
    "decide_all",
    "directory_identity",
    "distinct_directories",
    "guarded_project",
    "guarded_projects",
    "is_copilot_call",
    "is_saved_answer",
    "kiro_project_directory",
    "kiro_reason_line",
    "manifest_present",
    "parse_payload",
    "payload_directory",
    "read_project",
    "render",
    "run_hook",
]
