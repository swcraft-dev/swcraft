"""pytest rewrites the asserts of the ``tools`` helper modules in the scripts root."""

import tools_helpers


def test_every_tools_helper_module_is_loaded_by_the_rewriting_hook() -> None:
    assert tools_helpers.unrewritten() == []
