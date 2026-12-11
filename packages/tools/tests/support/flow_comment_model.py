"""An engine-written component whose events a user rewrote by hand as a flow list over several lines, a comment inside.

The line editor refuses to replace such a list whole (it would lose the comment), so every change that reaches the
list writes the file whole and the review warns before consent.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml
from engine_model import application_component, commit_on_scaffold, create, float32_types, sender_receiver, stored_path
from swcraft_tools.yaml_load import load_yaml_document

#: The comment inside the list.
COMMENT = "# c"
GROUP = {"group": "body"}
EVENTS_PATH = [{"field": "runnables"}, {"member": "Run"}, {"field": "events"}]


def commented_flow_model(project: Path, events: Callable[[list[dict[str, Any]]], None] | None = None) -> Path:
    """Commit the component ``Ctl``, its runnable ``Run`` with two timing events, then give it the hand-written list.

    Args:
        project: the project root; its model goes to ``project / "model"``.
        events: changes the stored events before the list is written, as a user's edit (dropping their ``uuid``).

    Returns:
        The path of ``Ctl``'s file.
    """
    timing = {"type": "timing", "period": 0.01}
    value = application_component(
        "Ctl",
        ports=[{"name": "pOut", "direction": "provide", "interface": "ISpeed"}],
        runnables=[{"name": "Run", "events": [dict(timing), dict(timing)]}],
    )
    commit_on_scaffold(
        project / "model", *float32_types(), sender_receiver("ISpeed", "speed", "float32"), create("swc", "Ctl", value)
    )
    path = stored_path(project, "swc", "Ctl", **GROUP)
    path.write_text(with_flow_events(path.read_text(encoding="utf-8"), events), encoding="utf-8", newline="\n")
    return path


def with_flow_events(text: str, events: Callable[[list[dict[str, Any]]], None] | None = None) -> str:
    """*text* with its one block list ``events`` written as a flow list over three lines, the comment on the first.

    Raises:
        ValueError: *text* holds no block list ``events`` as the writer writes it.
    """
    lines = text.split("\n")
    at = next((index for index, line in enumerate(lines) if line.strip() == "events:"), None)
    if at is None:
        raise ValueError("the text holds no block list `events`")
    indent = len(lines[at]) - len(lines[at].lstrip(" "))
    stop = at + 1
    while (
        stop < len(lines) and lines[stop].strip() and _column(lines[stop]) >= indent and _in_list(lines[stop], indent)
    ):
        stop += 1
    held = load_yaml_document("\n".join(line[indent:] for line in lines[at:stop]))["events"]
    if events is not None:
        events(held)
    first, second = (yaml.safe_dump(event, default_flow_style=True, sort_keys=False).strip() for event in held)
    pad = " " * (indent + 2)
    flow = [f"{' ' * indent}events: [", f"{pad}{first},  {COMMENT}", f"{pad}{second}]"]
    return "\n".join([*lines[:at], *flow, *lines[stop:]])


def _column(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _in_list(line: str, indent: int) -> bool:
    """Whether *line* belongs to the list led at *indent*: a dash at that column, or anything deeper."""
    return _column(line) > indent or line[indent:].startswith("- ")
