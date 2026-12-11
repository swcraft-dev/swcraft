"""``swcraft uuid assign|renew`` sends one ``update`` per element field, and changes nothing but the time it takes.

The oracle is the plan the command sent before, one ``update`` per value (:func:`_per_value_plan`, kept here as the
command had it): both plans run from copies of one model under ``fixed_uuids`` and must agree on the exit code, the
printed lines, every file byte for byte, every audit record, the verdict ``check-model`` gives afterwards, and every
refusal. The one difference allowed is the staged record's list of the operations sent and its count of them.

What this does not reach: a model whose shape none of these holds.
"""

from __future__ import annotations

import copy
import json
import shutil
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml
from engine_model import (
    application_component,
    commit_on_scaffold,
    create,
    float32_types,
    sender_receiver,
    stored_path,
)
from engine_refusal import model_tree
from fixed_uuids import remove_uuid_lines
from specimen_cache import copy_specimen
from swcraft_tools import element_identity
from swcraft_tools.auditor import AuditLog
from swcraft_tools.cli import main, uuid_command
from swcraft_tools.cli.uuid_command import Holder, Plan
from swcraft_tools.editing import engine
from swcraft_tools.editing.audit import AUDIT_FILENAME, CHANGE_SET_STAGED
from swcraft_tools.element_identity import UUID_FIELD
from swcraft_tools.yaml_load import load_yaml_document
from uuid_model_support import every_uuid_kind_model

GROUP = {"group": "body"}
TIMING = {"type": "timing", "period": 0.01}
HUB_PORTS = 70


# --- the plan the command sent before: one `update` per value ------------------------------------------------------


def _list_key(holder: Holder) -> tuple[Any, ...]:
    return holder.layer, holder.element, tuple(tuple(sorted(step.items())) for step in holder.path)


def _update(holder: Holder, path: Sequence[dict[str, Any]], value: Any) -> dict[str, Any]:
    address = {"layer": holder.layer, "element": holder.element, "path": [dict(step) for step in path]}
    return {"operation": "update", "address": address, "value": value}


def _restated_list(occurrences: Sequence[Holder], chosen: set[int]) -> dict[str, Any]:
    values = []
    for occurrence in sorted(occurrences, key=lambda holder: holder.position or 0):
        value = dict(occurrence.node.model_dump(mode="json", by_alias=True, exclude_defaults=True))
        value.pop(UUID_FIELD, None)
        uuid = element_identity.mint_uuid() if id(occurrence) in chosen else occurrence.held
        if uuid is not None:
            value[UUID_FIELD] = uuid
        values.append(value)
    return _update(occurrences[0], occurrences[0].path, values)


def _per_value_plan(holders: Sequence[Holder], chosen: set[int], *, dry_run: bool) -> Plan:
    plan = Plan()
    lists: dict[tuple[Any, ...], list[Holder]] = {}
    for holder in holders:
        if holder.position is not None:
            lists.setdefault(_list_key(holder), []).append(holder)
    restated: set[tuple[Any, ...]] = set()
    for holder in holders:
        if id(holder) not in chosen:
            continue
        plan.values += 1
        plan.named.add(holder.key)
        if dry_run:
            continue
        if holder.position is None:
            plan.operations.append(_update(holder, (*holder.path, {"field": UUID_FIELD}), element_identity.mint_uuid()))
            continue
        list_key = _list_key(holder)
        if list_key not in restated:
            restated.add(list_key)
            plan.operations.append(_restated_list(lists[list_key], chosen))
    return plan


# --- running the command ---------------------------------------------------------------------------------------------


def _main(project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *argv: str) -> Any:
    monkeypatch.setattr("sys.argv", ["swcraft", *argv, "--project", str(project / "swcraft.yaml")])
    try:
        main()
        code = 0
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _records(project: Path) -> list[dict[str, Any]]:
    """Every audit record but what changes per run (time, ids), the staged record's operations set aside."""
    log = project / "dist" / AUDIT_FILENAME
    records = []
    for entry in AuditLog(str(log)).get_entries() if log.is_file() else []:
        entry = copy.deepcopy(entry)
        entry.pop("timestamp")
        entry.pop("scope_id", None)
        entry["args"].pop("change_set_id", None)
        if entry["operation"] == CHANGE_SET_STAGED:
            assert set(entry["args"]) == {"baseline", "intent", "operations", "server_operations", "complete"}
            entry["args"].pop("operations")
            assert entry["result"].startswith("staged: ") and " operation(s), " in entry["result"]
            entry["result"] = entry["result"].split(" operation(s), ")[1]
        records.append(entry)
    return records


def _outcome(
    project: Path, plan: Callable[..., Plan] | None, argv: Sequence[str], monkeypatch, capsys, minted: list[str]
) -> dict[str, Any]:
    """Run ``swcraft uuid ARGV`` with *plan* (``None``: the command's own), the mint counting from 1."""
    minted.clear()
    sent: list[int] = []
    with monkeypatch.context() as patch:
        if plan is not None:
            patch.setattr(uuid_command, "_plan", lambda *a, **k: sent.append(1) or plan(*a, **k))
        code, out, err = _main(project, patch, capsys, "uuid", *argv)
    if plan is not None:
        # The duplicate refusal is given before any plan is made.
        assert sent or "swcraft uuid renew" in err, "the per-value plan was not reached"
    verdict = _main(project, monkeypatch, capsys, "check-model", "--format", "json")
    return {
        "exit": code,
        "out": out,
        "err": err.replace(str(project), "PROJECT"),
        "model": model_tree(project / "model"),
        "records": _records(project),
        "check-model": verdict,
    }


def _both_routes(
    project: Path, argv: Sequence[str], monkeypatch, capsys, minted: list[str]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The outcome of the field plan and of the per-value plan, each on its own copy of *project*."""
    fields, values = project.parent / "fields", project.parent / "values"
    shutil.copytree(project, fields)
    shutil.copytree(project, values)
    # A path's text is held equal across the two copies by naming each run's project the same way.
    outcome = _outcome(fields, None, argv, monkeypatch, capsys, minted)
    before = _outcome(values, _per_value_plan, argv, monkeypatch, capsys, minted)
    return outcome, before


# --- the models ------------------------------------------------------------------------------------------------------


def _commented(model_root: Path) -> None:
    """Give every element file a comment line on top and one after its first line, by hand."""
    for path in sorted(model_root.rglob("*.yaml"), key=lambda each: each.as_posix()):
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        text = "# written by hand\n" + lines[0] + "  # kept where it stands\n"[2:] + "".join(lines[1:])
        path.write_text(text, encoding="utf-8", newline="\n")


def _every_uuid_kind(root: Path) -> Path:
    # Its stated values are spelled as the fixed mint spells its own, so the engine mints at random here.
    fixed = element_identity.mint_uuid
    element_identity.mint_uuid = lambda: str(uuid.uuid4())
    try:
        every_uuid_kind_model(root / "model")
    finally:
        element_identity.mint_uuid = fixed
    remove_uuid_lines(root / "model")
    _commented(root / "model")
    return root


def _specimen(name: str) -> Callable[[Path], Path]:
    def build(root: Path) -> Path:
        copy_specimen(name, root)
        remove_uuid_lines(root / "model")
        _commented(root / "model")
        return root

    return build


def _hub(root: Path) -> Path:
    """``Hub`` of 70 ports and two runnables with events, reads and writes, stripped of its UUIDs by hand."""
    ports = [{"name": f"p{index}", "direction": "provide", "interface": "ISpeed"} for index in range(HUB_PORTS)]
    runnables = [
        {"name": "Run", "events": [dict(TIMING), dict(TIMING)], "writes": [{"port": "p0", "element": "speed"}]},
        {"name": "Other", "events": [dict(TIMING)]},
    ]
    commit_on_scaffold(
        root / "model",
        *float32_types(),
        sender_receiver("ISpeed", "speed", "float32"),
        create("swc", "Hub", application_component("Hub", ports=ports, runnables=runnables)),
    )
    remove_uuid_lines(root / "model")
    _commented(root / "model")
    return root


MODELS = {
    "every-uuid-kind": _every_uuid_kind,
    "basic-twin": _specimen("basic-twin"),
    "map-bound": _specimen("map-bound"),
    "hub": _hub,
}


def _edit(project: Path, name: str, change: Callable[[str], str]) -> None:
    path = stored_path(project, "swc", name, **GROUP)
    path.write_text(change(path.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")


# --- the tests -------------------------------------------------------------------------------------------------------


class TestTheFieldPlanChangesNothingButTheOperationsSent:
    @pytest.mark.parametrize("model", list(MODELS))
    def test_assign_gives_every_file_record_line_and_verdict_the_per_value_plan_gives(
        self, model: str, tmp_path: Path, fixed_uuids: list[str], monkeypatch, capsys
    ) -> None:
        project = MODELS[model](tmp_path / "project")

        fields, values = _both_routes(project, ["assign"], monkeypatch, capsys, fixed_uuids)

        assert fields["exit"] == 0, fields["err"]
        assert fields["model"] != model_tree(project / "model")
        assert fields == values

    def test_renew_gives_what_the_per_value_plan_gives(
        self, tmp_path: Path, fixed_uuids: list[str], monkeypatch, capsys
    ) -> None:
        project = _every_uuid_kind(tmp_path / "project")
        _main(project, monkeypatch, capsys, "uuid", "assign")
        held = load_yaml_document(stored_path(project, "swc", "Provider", **GROUP).read_text(encoding="utf-8"))
        port = held["ports"][0]["uuid"]
        _edit(project, "Consumer", lambda text: text.replace("ports:\n- ", f"ports:\n- uuid: {port}\n  ", 1))

        fields, values = _both_routes(project, ["renew"], monkeypatch, capsys, fixed_uuids)

        assert fields["exit"] == 0, fields["err"]
        assert fields == values

    def test_one_element_named_gives_what_the_per_value_plan_gives(
        self, tmp_path: Path, fixed_uuids: list[str], monkeypatch, capsys
    ) -> None:
        project = _hub(tmp_path / "project")

        fields, values = _both_routes(project, ["assign", "--element", "swc:Hub"], monkeypatch, capsys, fixed_uuids)

        assert fields["exit"] == 0, fields["err"]
        assert fields == values


class TestARefusalIsTheSameAndWritesNothing:
    def _refused_alike(self, project: Path, monkeypatch, capsys, minted: list[str]) -> str:
        tree = model_tree(project / "model")
        fields, values = _both_routes(project, ["assign"], monkeypatch, capsys, minted)
        assert fields["exit"] == 1
        assert fields == values
        assert fields["model"] == tree
        return str(fields["err"])

    def test_a_flow_style_port_declines_the_file(
        self, tmp_path: Path, fixed_uuids: list[str], monkeypatch, capsys
    ) -> None:
        project = _hub(tmp_path / "project")
        block = "- name: p1\n  direction: provide\n  interface: ISpeed\n"
        _edit(project, "Hub", lambda text: text.replace(block, "- {name: p1, direction: provide, interface: ISpeed}\n"))

        err = self._refused_alike(project, monkeypatch, capsys, fixed_uuids)

        assert "swc:Hub" in err and "written whole" in err

    def test_a_commented_flow_list_of_events_declines_the_file(
        self, tmp_path: Path, fixed_uuids: list[str], monkeypatch, capsys
    ) -> None:
        project = _hub(tmp_path / "project")
        block = "  events:\n  - type: timing\n    period: 0.01\n  - type: timing\n    period: 0.01\n"
        flow = "  events: [\n    {type: timing, period: 0.01},  # the first\n    {type: timing, period: 0.01}]\n"
        _edit(project, "Hub", lambda text: text.replace(block, flow) if block in text else pytest.fail(text))

        err = self._refused_alike(project, monkeypatch, capsys, fixed_uuids)

        assert "cannot be edited line by line" in err

    def test_a_model_the_validator_refuses_is_refused_alike(
        self, tmp_path: Path, fixed_uuids: list[str], monkeypatch, capsys
    ) -> None:
        project = _hub(tmp_path / "project")
        _edit(project, "Hub", lambda text: text.replace("element: speed", "element: missing", 1))

        err = self._refused_alike(project, monkeypatch, capsys, fixed_uuids)

        assert "Nothing was written" in err

    def test_a_duplicated_uuid_is_refused_alike(
        self, tmp_path: Path, fixed_uuids: list[str], monkeypatch, capsys
    ) -> None:
        project = _hub(tmp_path / "project")
        twin = "00000000-0000-4000-8000-999999999999"
        _edit(project, "Hub", lambda text: text.replace("- name: p0\n", f"- uuid: {twin}\n  name: p0\n", 1))
        _edit(project, "Hub", lambda text: text.replace("- name: p1\n", f"- uuid: {twin}\n  name: p1\n", 1))

        err = self._refused_alike(project, monkeypatch, capsys, fixed_uuids)

        assert "swcraft uuid renew" in err


class TestOneOperationPerField:
    def test_the_hub_is_sent_its_own_uuid_and_each_field_holding_a_value_to_add(
        self, tmp_path: Path, fixed_uuids: list[str], monkeypatch, capsys
    ) -> None:
        """Not one ``update`` per value: the engine validates the whole element after each operation."""
        project = _hub(tmp_path / "project")
        requests: list[dict[str, Any]] = []
        handle = engine.handle_request
        monkeypatch.setattr(
            engine, "handle_request", lambda request, **k: requests.append(request) or handle(request, **k)
        )

        start = len(fixed_uuids)

        code, _out, err = _main(project, monkeypatch, capsys, "uuid", "assign", "--element", "swc:Hub")

        assert code == 0, err
        (request,) = requests
        paths = [json.dumps(operation["address"]["path"]) for operation in request["operations"]]
        assert paths == [json.dumps([{"field": name}]) for name in ("uuid", "ports", "runnables")]
        ports = request["operations"][1]["value"]
        assert [port[UUID_FIELD] for port in ports] == fixed_uuids[start + 1 : start + 1 + HUB_PORTS]
        assert yaml.safe_dump(ports)  # a plain value the protocol carries
