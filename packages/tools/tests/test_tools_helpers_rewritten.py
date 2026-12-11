"""pytest rewrites the asserts of the ``tools`` helper modules in this suite."""

import tools_helpers


def test_every_tools_helper_module_is_loaded_by_the_rewriting_hook() -> None:
    assert tools_helpers.unrewritten() == []


def test_every_asserting_support_module_is_loaded_by_the_rewriting_hook() -> None:
    assert tools_helpers.unrewritten(tools_helpers.ASSERTING_SUPPORT_MODULES) == []
