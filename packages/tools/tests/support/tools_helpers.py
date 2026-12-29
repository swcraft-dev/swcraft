"""The helper modules of the ``tools`` suite, registered for pytest's assertion rewriting on import.

Import this module before any module of :data:`HELPER_MODULES`: a module already imported cannot be
registered, and pytest warns instead.
"""

from __future__ import annotations

import importlib

import pytest
from _pytest.assertion.rewrite import AssertionRewritingHook

#: The helper modules whose ``assert`` statements pytest rewrites.
HELPER_MODULES = (
    "call_bounds",
    "golden_models",
    "guide_site_support",
    "model_builders",
    "model_files",
    "parser_support",
    "process_support",
    "repo_paths",
    "repo_scripts",
    "skip_scan",
    "specimen_cache",
    "standalone_project",
    "toolchain_install",
)


#: The other support modules whose helpers assert: those of the split test files, registered the same way.
ASSERTING_SUPPORT_MODULES = (
    "component_import_support",
    "engine_refusal",
    "link_store_support",
    "merge_verdict_support",
    "model_import_support",
    "runtime_payloads_support",
)


def unrewritten(names: tuple[str, ...] = HELPER_MODULES) -> list[str]:
    """Import each module of *names* and return those pytest's rewriting hook did not load."""
    return [name for name in names if not isinstance(importlib.import_module(name).__loader__, AssertionRewritingHook)]


pytest.register_assert_rewrite(*HELPER_MODULES, *ASSERTING_SUPPORT_MODULES)
