"""``scripts/agent_recipes.py`` reads a recipe section and How-to recipe blocks, and refuses a malformed one."""

from __future__ import annotations

import pytest
from repo_scripts import agent_recipes_module

parser = agent_recipes_module()


def test_the_section_extractor_stops_at_a_rule_and_at_a_heading() -> None:
    body = f"{parser.SECTION_HEADING}\n\ntext\n"
    assert parser.recipe_section(f"# P\n\n{body}---\n\n## Next\n") == body
    assert parser.recipe_section(f"# P\n\n{body}## Next\n") == body


_HOW_TO_PAGE = """# A page

## Steps { #steps }

<!-- recipe: Ports that nothing connects -->

Count first, then page.

```json
{"tool": "read", "arguments": {"address": {"layer": "swc"}, "form": "count", "members": "ports"}}
```

```json
{"tool": "read", "arguments": {"address": {"layer": "swc"}, "form": "index", "members": "ports", "limit": 20}}
```

<!-- recipe: What a change affects -->

```json
{"tool": "impact_of", "arguments": {"name": "<INTERFACE>", "form": "count", "direction": "up", "depth": 1}}
```

## After { #after }

```json
{"tool": "find", "arguments": {"names": ["X"]}}
```
"""


def test_a_how_to_recipe_block_is_a_recipe() -> None:
    first, second = parser.parse_how_to_recipes(_HOW_TO_PAGE)
    assert first.title == "Ports that nothing connects"
    assert first.tool == "read"
    assert [request["form"] for request in first.requests] == ["count", "index"]
    assert "Count first, then page." in first.body
    assert second.title == "What a change affects"
    assert second.tool == "impact_of"
    assert len(second.requests) == 1, "a block ends at the next heading; the find after it is a step"


def test_a_recipe_block_naming_two_tools_is_refused() -> None:
    page = (
        "<!-- recipe: Mixed -->\n\n"
        '```json\n{"tool": "read", "arguments": {"address": {"layer": "swc"}, "form": "count"}}\n```\n\n'
        '```json\n{"tool": "find", "arguments": {"names": ["X"]}}\n```\n'
    )
    with pytest.raises(parser.RecipeError, match="names one tool"):
        parser.parse_how_to_recipes(page)


def test_a_page_without_recipe_blocks_has_no_recipe() -> None:
    assert parser.parse_how_to_recipes('# A page\n\n```json\n{"tool": "find", "arguments": {}}\n```\n') == []


def _recipe(title: str) -> parser.Recipe:
    return parser.Recipe(title=title, tool="read", requests=({"address": {"layer": "swc"}, "form": "count"},))


def test_a_title_in_both_places_is_refused() -> None:
    profile = [_recipe("Ports that nothing connects"), _recipe("Tasks that run on a core")]
    how_to = [_recipe("Tasks that run on a core")]
    with pytest.raises(parser.RecipeError, match=r"one source; .*\['Tasks that run on a core'\]"):
        parser.one_source_per_title(profile, how_to)


def test_a_title_twice_in_one_source_is_refused() -> None:
    with pytest.raises(parser.RecipeError, match=r"more than once in the How-to pages"):
        parser.one_source_per_title([], [_recipe("A"), _recipe("A")])
    with pytest.raises(parser.RecipeError, match=r"more than once in the profile"):
        parser.one_source_per_title([_recipe("A"), _recipe("A")], [])


def test_distinct_titles_from_both_sources_are_returned_in_order() -> None:
    profile = [_recipe("A"), _recipe("B")]
    how_to = [_recipe("C")]
    assert parser.one_source_per_title(profile, how_to) == [*profile, *how_to]


def test_a_file_without_the_section_or_with_two_is_refused() -> None:
    with pytest.raises(parser.RecipeError, match="expected one"):
        parser.recipe_section("# P\n\ntext\n")
    with pytest.raises(parser.RecipeError, match="found 2"):
        parser.recipe_section(f"{parser.SECTION_HEADING}\n\n{parser.SECTION_HEADING}\n")


def test_a_profile_recipe_naming_its_tool_other_than_once_is_refused() -> None:
    section = f"{parser.SECTION_HEADING}\n\n### No tool\n\ntext\n"
    with pytest.raises(parser.RecipeError, match="names its tool once"):
        parser.parse_recipes(section)
    section = f"{parser.SECTION_HEADING}\n\n### Two tools\n\nTool: `read`\nTool: `find`\n"
    with pytest.raises(parser.RecipeError, match="names its tool once"):
        parser.parse_recipes(section)
