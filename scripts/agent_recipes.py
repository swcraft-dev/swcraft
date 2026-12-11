"""Read the recipes the agents are given: the profile's section and the user guide's How-to recipe blocks.

The SWCraft Architect profile (the template's and the extension's copy) and SWCraft's own agent prompt carry
one section, "Recipes for common questions"; the How-to pages carry recipe blocks. :func:`all_recipes` reads
both as the same :class:`Recipe`, every title once. A malformed recipe is refused with a :class:`RecipeError`.

Not a command: ``packages/tools/tests/test_agent_recipes.py`` runs the recipes, and ``measure_forms.py``
sends them to a server. Both load this module by path under one name, so a process holds one module object.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import swcraft_tools

REPO_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_ROOT = Path(swcraft_tools.__file__).resolve().parent / "templates" / "vehicle-architecture"

#: The three files that carry the section.
TEMPLATE_PROFILE = TEMPLATE_ROOT / ".github" / "agents" / "swcraft-architect.agent.md"
BUNDLED_PROFILE = REPO_ROOT / "vscode_extension" / "fixtures" / "agents" / "swcraft-architect.agent.md"
AGENT_PROMPT = REPO_ROOT / "packages" / "agent" / "src" / "swcraft_agent" / "agent-system-prompt.md"
RECIPE_FILES = (TEMPLATE_PROFILE, BUNDLED_PROFILE, AGENT_PROMPT)

SECTION_HEADING = "## Recipes for common questions"

_TOOL_LINE = re.compile(r"^Tool: `([a-z_]+)`", re.MULTILINE)
_JSON_BLOCK = re.compile(r"^```json\n(.*?)\n```$", re.MULTILINE | re.DOTALL)
#: A recipe request's placeholder string (``<COMPONENT>``).
PLACEHOLDER = re.compile(r"<[A-Z_]+>")

#: The guide's How-to section, whose pages carry recipe blocks.
HOW_TO_DIR = REPO_ROOT / "docs" / "guide" / "how-to"

#: A recipe block's title comment on a How-to page: ``<!-- recipe: <title> -->``.
_RECIPE_COMMENT = re.compile(r"^<!-- recipe: (\S(?:.*\S)?) -->$", re.MULTILINE)

#: What ends a recipe block: the next heading.
_HEADING = re.compile(r"^#{1,6} ", re.MULTILINE)


class RecipeError(ValueError):
    """A recipe, a recipe section or a set of recipes that breaks a rule of their form."""


@dataclass(frozen=True)
class Recipe:
    """One recipe: its title, the tool it calls, and that tool's requests."""

    title: str
    tool: str
    requests: tuple[dict[str, Any], ...]
    #: The recipe's text under its heading, the requests included.
    body: str = ""


def recipe_section(text: str) -> str:
    """Return the section from its heading to the next ``## `` heading or ``---`` rule."""
    lines = text.splitlines(keepends=True)
    starts = [index for index, line in enumerate(lines) if line.rstrip("\n") == SECTION_HEADING]
    if len(starts) != 1:
        raise RecipeError(f"expected one {SECTION_HEADING!r}, found {len(starts)}")
    body = [lines[starts[0]]]
    for line in lines[starts[0] + 1 :]:
        if line.startswith("## ") or line.rstrip("\n") == "---":
            break
        body.append(line)
    return "".join(body)


def parse_recipes(section: str) -> list[Recipe]:
    """Return each ``### `` recipe of *section*; a recipe naming its tool other than once is refused."""
    recipes = []
    for chunk in section.split("\n### ")[1:]:
        title, _, body = chunk.partition("\n")
        tools = _TOOL_LINE.findall(body)
        if len(tools) != 1:
            raise RecipeError(f"{title!r} names its tool once (`Tool: ...`), found {tools}")
        requests = tuple(json.loads(block) for block in _JSON_BLOCK.findall(body))
        recipes.append(Recipe(title=title.strip(), tool=tools[0], requests=requests, body=body))
    return recipes


def section_of(path: Path) -> str:
    """Return the recipe section of the file at *path*."""
    return recipe_section(path.read_text(encoding="utf-8"))


def parse_how_to_recipes(text: str) -> list[Recipe]:
    """Return each recipe block of a How-to page, as the same :class:`Recipe` a profile recipe is.

    A block runs from its ``<!-- recipe: <title> -->`` comment to the next recipe comment or heading; its
    requests are the ``arguments`` of its call blocks. A block whose calls name two tools, or none, is
    refused: a recipe is one tool's requests.
    """
    recipes = []
    comments = list(_RECIPE_COMMENT.finditer(text))
    for number, comment in enumerate(comments):
        end = comments[number + 1].start() if number + 1 < len(comments) else len(text)
        body = text[comment.end() : end]
        heading = _HEADING.search(body)
        if heading is not None:
            body = body[: heading.start()]
        calls = [json.loads(block) for block in _JSON_BLOCK.findall(body)]
        tools = sorted({call["tool"] for call in calls})
        if len(tools) != 1:
            raise RecipeError(f"the recipe block {comment.group(1)!r} names one tool, found {tools}")
        recipes.append(
            Recipe(
                title=comment.group(1),
                tool=tools[0],
                requests=tuple(call["arguments"] for call in calls),
                body=body,
            )
        )
    return recipes


def how_to_recipes() -> list[Recipe]:
    """Return every How-to page's recipe blocks, the pages in path order."""
    recipes: list[Recipe] = []
    for path in sorted(HOW_TO_DIR.glob("*.md"), key=lambda path: path.as_posix()):
        recipes.extend(parse_how_to_recipes(path.read_text(encoding="utf-8")))
    return recipes


def one_source_per_title(profile: list[Recipe], how_to: list[Recipe]) -> list[Recipe]:
    """Return *profile*'s recipes, then *how_to*'s; a title twice in one source or in both is refused."""
    profile_titles = [recipe.title for recipe in profile]
    how_to_titles = [recipe.title for recipe in how_to]
    for titles, where in ((profile_titles, "the profile"), (how_to_titles, "the How-to pages")):
        repeated = sorted({title for title in titles if titles.count(title) > 1})
        if repeated:
            raise RecipeError(f"a recipe title stands more than once in {where}: {repeated}")
    both = sorted(set(profile_titles) & set(how_to_titles))
    if both:
        raise RecipeError(f"a recipe has one source; in the profile and on a How-to page: {both}")
    return [*profile, *how_to]


def all_recipes() -> list[Recipe]:
    """Return the profile's recipes, then the How-to pages' recipe blocks, every title once.

    Not reached: a call block outside a recipe block, a page's step.
    """
    return one_source_per_title(parse_recipes(section_of(TEMPLATE_PROFILE)), how_to_recipes())
