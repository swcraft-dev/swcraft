"""pytest rewrites the asserts of the ``tools`` helper modules the agent suite imports."""

import tools_helpers

#: The modules of :data:`tools_helpers.HELPER_MODULES` this suite imports. The others are not importable here:
#: this tree's own ``scratch_git`` comes first on its ``pythonpath`` and lacks what ``standalone_project`` imports.
AGENT_IMPORTED_HELPERS = ("model_builders", "model_files", "repo_paths")


def test_every_tools_helper_module_the_suite_imports_is_loaded_by_the_rewriting_hook() -> None:
    assert set(AGENT_IMPORTED_HELPERS) <= set(tools_helpers.HELPER_MODULES)
    assert tools_helpers.unrewritten(AGENT_IMPORTED_HELPERS) == []
