"""A large change over the live server: refused whole, planned, then approved and committed item by item.

The change is the agent task benchmark's task 38, on a copy of its bench, and the person is a thread that answers the
panel's files as the VS Code extension does. What the model became is compared with the texts that person was shown, so
a change nobody saw fails here. The benchmark's own checker then judges the finished run.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import swcraft_mcp.server as server
from protocol_client import ToolCallResult, audit_records, call
from repo_scripts import AGENT_TASK_BENCH, agent_task_check_module, copy_agent_task_bench
from scratch_git import git
from scripted_panel import Panel, install_the_extension
from swcraft_tools.editing.change_plans import PlanBook
from swcraft_tools.editing.plan_review import ReviewLimit
from swcraft_tools.yaml_load import load_yaml_document

from mcp_tests.test_review_mode import set_mode

CHECK = agent_task_check_module()
TASK = "38-hill-hold-function"
INTENT = "Add the hill hold function"

Model = dict[str, dict[str, dict[str, Any]]]

#: Each component's runnable, the signals it reads and the signals it writes.
COMPONENTS = {
    "SlopeSensor": ("SenseSlope", (), ("RoadSlope",)),
    "HillHoldController": ("DecideHold", ("RoadSlope",), ("HillHoldRequest",)),
    "HillHoldActuator": ("HoldBrake", ("HillHoldRequest",), ("HillHoldStatus",)),
    "HillHoldIndicator": ("ShowHold", ("HillHoldStatus",), ()),
}

#: Each signal's data element; its interface is `I` and its name, its ports `p` and `r` and its name.
SIGNALS = {"RoadSlope": "slope", "HillHoldRequest": "request", "HillHoldStatus": "status"}

#: One entry of a shown delta: its number, its operation and the address, with the value's lines after it.
ENTRY = re.compile(r"^  \d+\. (\w+) (\w+)/(\w+)(?:\.(\w+) ?\[.*\])?$")


def create(layer: str, element: str, value: dict[str, Any], *path: dict[str, Any]) -> dict[str, Any]:
    address = {"layer": layer, "element": element} | ({"path": list(path)} if path else {})
    return {"operation": "create", "address": address, "value": value}


def interface(signal: str) -> dict[str, Any]:
    element = {"name": SIGNALS[signal], "implementation_type": "uint8"}
    return create(
        "interfaces", f"I{signal}", {"name": f"I{signal}", "kind": "sender_receiver", "data_elements": [element]}
    )


def component(name: str) -> dict[str, Any]:
    runnable, read, written = COMPONENTS[name]
    ports = [
        {"name": f"{letter}{signal}", "direction": direction, "interface": f"I{signal}"}
        for letter, direction, signals in (("r", "require", read), ("p", "provide", written))
        for signal in signals
    ]
    behavior = {
        "name": runnable,
        "events": [{"type": "timing", "period": 0.1}],
        "reads": [{"port": f"r{signal}", "element": SIGNALS[signal]} for signal in read],
        "writes": [{"port": f"p{signal}", "element": SIGNALS[signal]} for signal in written],
    }
    value = {
        "name": name,
        "group": "application",
        "type": "application",
        "ports": ports,
        "runnables": [behavior],
        "memory": {"RAM": 512},
        "handle_termination_and_restart": "no_support",
    }
    return create("swc", name, value)


def connector(signal: str) -> dict[str, Any]:
    sender = next(name for name, (_, _, written) in COMPONENTS.items() if signal in written)
    receiver = next(name for name, (_, read, _) in COMPONENTS.items() if signal in read)
    name = f"{sender}To{receiver}"
    ends = {"from": {"swc": sender, "port": f"p{signal}"}, "to": {"swc": receiver, "port": f"r{signal}"}}
    return create("connectors", name, {"name": name, **ends})


def instance(name: str) -> dict[str, Any]:
    member = {"name": name, "type": name}
    return create("compositions", "VehicleControl", member, {"field": "members"}, {"member": name})


def mapping(name: str) -> dict[str, Any]:
    row = {"swc": name, "runnable": COMPONENTS[name][0]}
    return create("tasks", "Task_100ms", row, {"field": "runnables"}, {"member": row})


#: The function in dependency order: an item's title and the operations that carry it out.
ITEMS: dict[str, list[dict[str, Any]]] = {
    "The three interfaces": [interface(signal) for signal in SIGNALS],
    "The four components": [component(name) for name in COMPONENTS],
    "Instances, connectors and schedule": [
        *(instance(name) for name in COMPONENTS),
        *(connector(signal) for signal in SIGNALS),
        *(mapping(name) for name in COMPONENTS),
    ],
}


def stated_items() -> list[dict[str, Any]]:
    """The items as `change_plan` takes them, each with the elements its operations address."""
    return [
        {
            "title": title,
            "elements": [
                {"layer": layer, "element": element}
                for layer, element in dict.fromkeys(
                    (operation["address"]["layer"], operation["address"]["element"]) for operation in operations
                )
            ],
        }
        for title, operations in ITEMS.items()
    ]


def without_empties(value: Any) -> Any:
    """*value* without what the review text folds into its *(not set: …)* lines."""
    if isinstance(value, dict):
        kept = {key: without_empties(item) for key, item in value.items()}
        return {key: item for key, item in kept.items() if item not in (None, "", [], {})}
    if isinstance(value, list):
        return [without_empties(item) for item in value]
    return value


def apply_shown(model: Model, text: str) -> set[str]:
    """Apply to *model* what *text* shows and nothing else: created elements, and members added to one.

    Returns the files it shows as touched. A component's `group` is its directory and no field of its file.
    """
    entries: list[tuple[re.Match[str], list[str]]] = []
    for line in text.partition("The exact delta")[2].splitlines()[1:]:
        if line.startswith("       "):
            if not line.lstrip().startswith("(not set: "):
                entries[-1][1].append(line)
        elif re.match(r"  \d+\. ", line):
            heading = ENTRY.match(line)
            assert heading is not None and heading[1] == "create", line
            entries.append((heading, []))
    assert entries
    files = set()
    for heading, lines in entries:
        _, layer, element, field = heading.groups()
        value = load_yaml_document("\n".join(lines))
        directory = layer
        if field is None:
            assert element not in model[layer]
            if layer == "swc":
                directory = f"{layer}/{value.pop('group')}"
            model[layer][element] = value
        else:
            model[layer][element].setdefault(field, []).append(value)
        files.add(f"model/{directory}/{element}.yaml")
    return files


def unseen_changes(project: Path, texts: list[str]) -> set[Any]:
    """What differs between *project* and the bench with the deltas of *texts* applied: files, then elements."""
    shown = CHECK.read_model(AGENT_TASK_BENCH)
    files: set[str] = set().union(*(apply_shown(shown, text) for text in texts))
    elements = CHECK.changed_elements(without_empties(shown), without_empties(CHECK.read_model(project)))
    return (files ^ {line[3:] for line in model_status(project)}) | elements


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A committed copy of the bench, served in the panel mode with the extension installed."""
    root = copy_agent_task_bench(tmp_path)
    git("init", "-q", cwd=root)
    git("add", "-A", cwd=root)
    git("commit", "-q", "-m", "the bench", cwd=root)
    monkeypatch.setenv("SWCRAFT_MANIFEST", str(root / "swcraft.yaml"))
    monkeypatch.setattr(server, "_PROJECT", None)
    monkeypatch.setattr(server, "_PLANS", PlanBook(ReviewLimit()))
    set_mode(monkeypatch, server.REVIEW_PANEL)
    install_the_extension()
    return root


def model_status(project: Path) -> list[str]:
    """One line for each model file that differs from the committed bench."""
    return git("status", "--porcelain", "-uall", "--", "model", cwd=project).stdout.splitlines()


def send(operations: list[dict[str, Any]], **token: str) -> ToolCallResult:
    baseline = call("discover").structured["baseline"]
    return call("change_set", baseline=baseline, intent=INTENT, operations=operations, **token)


def test_a_large_change_is_planned_and_committed_item_by_item(project: Path) -> None:
    panel = Panel(*["approve"] * (1 + len(ITEMS)))
    with panel.running():
        refused = send([operation for operations in ITEMS.values() for operation in operations]).structured
        assert refused["error"] == "plan-required" and "change_plan" in refused["message"]
        assert panel.records == [] and model_status(project) == []

        plan = call("change_plan", intent=INTENT, items=stated_items()).structured
        assert plan["status"] == "approved"
        for number, operations in enumerate(ITEMS.values(), start=1):
            answer = send(operations, plan_item=f"{plan['plan']}/{number}")
            assert answer.structured.get("status") == "committed", json.dumps(answer.structured)
            assert CHECK.check_model_errors(project) == []

    assert panel.kinds == ["plan", "delta", "delta", "delta"]
    reviews = panel.records[1:]
    states = [[item["state"] for item in review["plan"]["items"]] for review in reviews]
    assert states == [
        ["in_review", "open", "open"],
        ["committed", "in_review", "open"],
        ["committed", "committed", "in_review"],
    ]
    assert not any("WARNING" in review["text"] for review in reviews)
    texts = [review["text"] for review in reviews]
    assert unseen_changes(project, texts) == set()

    # Twelve files, and no line the bench held was removed or rewritten.
    assert len(model_status(project)) == 12
    assert all(line.split()[1] == "0" for line in git("diff", "--numstat", cwd=project).stdout.splitlines())

    assert CHECK.check_task(project, CHECK.load_task(TASK)) == []
    closed = audit_records(project)[-1]
    assert (closed["operation"], closed["result"]) == ("change_plan_closed", "finished")

    # The comparison itself: a change that no review showed is found.
    path = project / "model" / "swc" / "application" / "SlopeSensor.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "asil: B\n", encoding="utf-8", newline="\n")
    assert unseen_changes(project, texts) == {("swc", "SlopeSensor")}


def test_one_whole_item_passes_the_checker_by_its_recorded_reason(project: Path) -> None:
    """The plan's record carries the reason, which is how the checker tells such an item from an unplanned one."""
    elements = [element for item in stated_items() for element in item["elements"]]
    item = {"title": "The whole function", "elements": elements, "whole_reason": "It is reviewed as one diagram"}
    with Panel("approve", "approve").running():
        plan = call("change_plan", intent=INTENT, items=[item]).structured
        whole = [operation for operations in ITEMS.values() for operation in operations]
        assert send(whole, plan_item=plan["next_item"]).structured["status"] == "committed"
    assert CHECK.check_task(project, CHECK.load_task(TASK)) == []

    log = project / "dist" / "audit.jsonl"
    records = audit_records(project)
    for record in records:
        if "whole_reasons" in record["args"]:
            record["args"]["whole_reasons"] = [None]
    log.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8", newline="\n")
    failures = CHECK.check_task_coded(project, CHECK.load_task(TASK))
    assert [failure.code for failure in failures] == ["change-sets.over-limit"]
