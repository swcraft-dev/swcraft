"""``swcraft uuid assign|renew``: ``uuid`` values written through the editing engine, and nothing else.

Every model is committed through the engine under ``fixed_uuids``. A model without UUIDs is an engine-written model
whose files were stripped of them by hand, as a model written before the field existed; a model holding a
duplicate is an engine-written model whose file was edited by hand, as a user would.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from engine_model import (
    application_component,
    commit_on_scaffold,
    create,
    float32_types,
    layer_of,
    read,
    requirement,
    sender_receiver,
    stored_path,
)
from engine_refusal import model_tree
from fixed_uuids import fixed_uuid, unheld_uuid_places, without_uuids
from swcraft_tools import session as session_mod
from swcraft_tools import yaml_text_edit
from swcraft_tools._version import __version__
from swcraft_tools.auditor import AuditLog
from swcraft_tools.authorization import SafetyChange, SafetyChangeKind, SafetyVerdict
from swcraft_tools.cli import main, uuid_command
from swcraft_tools.editing import engine
from swcraft_tools.editing.audit import AUDIT_FILENAME, CHANGE_SET_APPROVED, CHANGE_SET_COMMITTED
from swcraft_tools.editing.engine import ChangeSetProposal
from swcraft_tools.yaml_load import load_yaml_document

GROUP = {"group": "body"}
TIMING = {"type": "timing", "period": 0.01}
EVENTS = [{"field": "runnables"}, {"member": "Run"}, {"field": "events"}]


def _component(name: str) -> dict[str, Any]:
    value = application_component(
        name,
        ports=[{"name": "pOut", "direction": "provide", "interface": "ISpeed"}],
        runnables=[{"name": "Run", "events": [dict(TIMING), dict(TIMING)]}],
    )
    return create("swc", name, value)


@pytest.fixture
def project(tmp_path: Path, fixed_uuids: list[str]) -> Path:
    """The scaffold, ``float32``, ``ISpeed``, the components ``Ctl`` and ``Twin`` and ``REQ-1``, every UUID minted."""
    commit_on_scaffold(
        tmp_path / "model",
        *float32_types(),
        sender_receiver("ISpeed", "speed", "float32"),
        _component("Ctl"),
        _component("Twin"),
        requirement("REQ-1", "Speed", "The speed is published."),
    )
    return tmp_path


def _edit(project: Path, layer: str, name: str, change: Callable[[dict[str, Any]], None], **placement: str) -> None:
    """Apply *change* to the stored document of *name* by hand, as a user editing the file would."""
    path = stored_path(project, layer, name, **placement)
    document = load_yaml_document(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")


def _strip(document: dict[str, Any]) -> None:
    stripped = without_uuids(document)
    document.clear()
    document.update(stripped)


def _stripped(project: Path, *names: str) -> Path:
    for name in names:
        if name == "ISpeed":
            _edit(project, "interfaces", name, _strip)
        else:
            _edit(project, "swc", name, _strip, **GROUP)
    return project


def _run(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *argv: str
) -> tuple[int, str, str]:
    """``swcraft uuid ARGV --project …`` in process: ``(exit code, stdout, stderr)``."""
    monkeypatch.setattr("sys.argv", ["swcraft", "uuid", *argv, "--project", str(project / "swcraft.yaml")])
    try:
        main()
        code = 0
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _model(project: Path) -> dict[str, bytes]:
    return model_tree(project / "model")


def _uuids(value: Any) -> list[str | None]:
    """Every ``uuid`` *value* states, depth first."""
    if isinstance(value, dict):
        own = [value["uuid"]] if "uuid" in value else []
        return own + [held for key, item in value.items() if key != "uuid" for held in _uuids(item)]
    if isinstance(value, list):
        return [held for item in value for held in _uuids(item)]
    return []


def _audit(project: Path) -> list[dict[str, Any]]:
    log = project / "dist" / AUDIT_FILENAME
    return AuditLog(str(log)).get_entries() if log.is_file() else []


def _check_model(project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> int:
    monkeypatch.setattr("sys.argv", ["swcraft", "check-model", "--project", str(project / "swcraft.yaml")])
    try:
        main()
    except SystemExit as exc:
        capsys.readouterr()
        return exc.code if isinstance(exc.code, int) else 1
    capsys.readouterr()
    return 0


def _share(project: Path, holder: str, donor_value: str, at: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
    """Give the node *at* selects in *holder*'s file the UUID *donor_value*, by hand."""
    _edit(project, "swc", holder, lambda document: at(document).update(uuid=donor_value), **GROUP)


def _uuid_led_port(project: Path) -> str:
    """Give Twin's port Ctl's port UUID and move that ``uuid`` to the dash line of Ctl's port, by hand; return it."""
    held = read(project, "swc", "Ctl")["ports"][0]["uuid"]
    _share(project, "Twin", held, lambda document: document["ports"][0])
    path = stored_path(project, "swc", "Ctl", **GROUP)
    block = f"- name: pOut\n  direction: provide\n  interface: ISpeed\n  uuid: {held}\n"
    text = path.read_text(encoding="utf-8")
    assert block in text
    led = f"- uuid: {held}\n  name: pOut\n  direction: provide\n  interface: ISpeed\n"
    path.write_text(text.replace(block, led), encoding="utf-8", newline="\n")
    return held


class TestAssign:
    def test_the_whole_model_gets_every_missing_uuid_and_nothing_else(
        self, project: Path, fixed_uuids: list[str], monkeypatch, capsys
    ) -> None:
        _stripped(project, "Ctl", "ISpeed")
        twin = _model(project)["swc/body/Twin.yaml"]
        minted = len(fixed_uuids)

        code, out, err = _run(project, monkeypatch, capsys, "assign")

        assert (code, err) == (0, "")
        assert unheld_uuid_places(project / "model") == []
        ctl = read(project, "swc", "Ctl")
        assert _uuids(ctl) == [fixed_uuid(n) for n in range(minted + 1, minted + 6)]
        events = ctl["runnables"][0]["events"]
        assert events[0]["uuid"] != events[1]["uuid"]
        assert _model(project)["swc/body/Twin.yaml"] == twin
        assert "Assigned 7 UUID(s) in 2 element(s):" in out
        assert "swc:Ctl" in out and "interfaces:ISpeed" in out

    def test_element_fills_that_element_alone(self, project: Path, monkeypatch, capsys) -> None:
        _stripped(project, "Ctl", "ISpeed")
        speed = _model(project)["interfaces/ISpeed.yaml"]

        code, out, _err = _run(project, monkeypatch, capsys, "assign", "--element", "swc:Ctl")

        assert code == 0
        assert _model(project)["interfaces/ISpeed.yaml"] == speed
        assert None not in _uuids(read(project, "swc", "Ctl"))
        assert len(_uuids(read(project, "swc", "Ctl"))) == 5
        assert "Assigned 5 UUID(s) in 1 element(s):" in out

    def test_each_file_changes_by_added_lines_only(self, project: Path, monkeypatch, capsys) -> None:
        _stripped(project, "Ctl")
        path = stored_path(project, "swc", "Ctl", **GROUP)
        before = path.read_text(encoding="utf-8").splitlines()

        _run(project, monkeypatch, capsys, "assign")

        after = path.read_text(encoding="utf-8").splitlines()
        added = [line for line in after if line.strip().startswith("uuid:")]
        assert [line for line in after if line not in added] == before
        assert len(added) == 5

    def test_a_second_run_writes_nothing(self, project: Path, monkeypatch, capsys) -> None:
        _stripped(project, "Ctl")
        _run(project, monkeypatch, capsys, "assign")
        tree, records = _model(project), len(_audit(project))

        code, out, _err = _run(project, monkeypatch, capsys, "assign")

        assert code == 0
        assert out.startswith("Nothing to assign")
        assert (_model(project), len(_audit(project))) == (tree, records)

    def test_dry_run_counts_and_writes_nothing(
        self, project: Path, fixed_uuids: list[str], monkeypatch, capsys
    ) -> None:
        _stripped(project, "Ctl", "ISpeed")
        tree, minted = _model(project), len(fixed_uuids)

        code, out, _err = _run(project, monkeypatch, capsys, "assign", "--dry-run")

        assert code == 0
        assert out.splitlines()[0] == "Would assign 7 UUID(s) in 2 element(s); nothing was written:"
        assert (_model(project), len(fixed_uuids), _audit(project)) == (tree, minted, [])

    def test_a_duplicated_uuid_refuses_naming_the_holders_and_renew(self, project: Path, monkeypatch, capsys) -> None:
        _stripped(project, "ISpeed")
        _share(project, "Twin", read(project, "swc", "Ctl")["uuid"], lambda document: document)
        tree = _model(project)

        code, _out, err = _run(project, monkeypatch, capsys, "assign")

        assert code == 1
        assert "element swc:Ctl" in err and "element swc:Twin" in err
        assert "swcraft uuid renew" in err
        assert _model(project) == tree

    def test_a_list_item_led_by_its_dash_line_gets_one_added_line(self, project: Path, monkeypatch, capsys) -> None:
        """A port without a ``uuid`` whose first key shares the item's dash line gains one ``uuid`` line alone."""
        _edit(project, "swc", "Ctl", lambda document: document["ports"][0].pop("uuid"), **GROUP)
        path = stored_path(project, "swc", "Ctl", **GROUP)
        before = path.read_text(encoding="utf-8").splitlines(keepends=True)
        assert "- name: pOut\n" in before

        code, out, err = _run(project, monkeypatch, capsys, "assign", "--element", "swc:Ctl")

        assert (code, err) == (0, ""), err
        assert "Assigned 1 UUID(s) in 1 element(s):" in out
        after = path.read_text(encoding="utf-8").splitlines(keepends=True)
        added = [line for line in after if line not in before]
        assert added == [f"  uuid: {read(project, 'swc', 'Ctl')['ports'][0]['uuid']}\n"]
        assert [line for line in after if line not in added] == before
        assert _check_model(project, monkeypatch, capsys) == 0

    def test_a_requirement_is_named_by_its_id(self, project: Path, monkeypatch, capsys) -> None:
        code, out, _err = _run(project, monkeypatch, capsys, "assign", "--element", f"{layer_of('requirement')}:REQ-1")

        assert code == 0
        assert out.startswith("Nothing to assign")


#: More ports than the line editor's limit on places changed in one file.
HUB_PORTS = 70

#: The hand-written comment ``Hub``'s file opens with.
HUB_COMMENT = "the hub, written by hand"


@pytest.fixture
def hub(tmp_path: Path, fixed_uuids: list[str]) -> Path:
    """The scaffold, ``float32``, ``ISpeed`` and ``Hub``, of 70 ports and one timed runnable, stripped by hand.

    A comment is added by hand too: a file in the writer's form would come out of a whole write with its added
    lines alone, and the command declines a whole write only of a file it would change beyond them.
    """
    ports = [{"name": f"p{index}", "direction": "provide", "interface": "ISpeed"} for index in range(HUB_PORTS)]
    value = application_component("Hub", ports=ports, runnables=[{"name": "Run", "events": [dict(TIMING)]}])
    commit_on_scaffold(
        tmp_path / "model", *float32_types(), sender_receiver("ISpeed", "speed", "float32"), create("swc", "Hub", value)
    )
    _edit(tmp_path, "swc", "Hub", _strip, **GROUP)
    path = stored_path(tmp_path, "swc", "Hub", **GROUP)
    path.write_text(f"# {HUB_COMMENT}\n{path.read_text(encoding='utf-8')}", encoding="utf-8", newline="\n")
    return tmp_path


class TestPastTheLinePlaceLimit:
    def test_the_hub_holds_more_ports_than_the_line_editors_limit(self) -> None:
        assert HUB_PORTS > yaml_text_edit._EDIT_LIMIT

    def test_a_component_needing_more_additions_than_the_limit_commits_in_one_change_set(
        self, hub: Path, fixed_uuids: list[str], monkeypatch, capsys
    ) -> None:
        path = stored_path(hub, "swc", "Hub", **GROUP)
        before = path.read_text(encoding="utf-8").splitlines()
        minted = len(fixed_uuids)

        code, out, err = _run(hub, monkeypatch, capsys, "assign")

        assert (code, err) == (0, ""), err
        assert "Assigned 73 UUID(s) in 1 element(s):" in out
        assert sorted(_uuids(read(hub, "swc", "Hub"))) == [fixed_uuid(n) for n in range(minted + 1, minted + 74)]
        assert [entry["operation"] for entry in _audit(hub)].count(CHANGE_SET_COMMITTED) == 1
        after = path.read_text(encoding="utf-8").splitlines()
        added = [line for line in after if line.strip().startswith("uuid:")]
        assert [line for line in after if line not in added] == before
        assert len(added) == 73
        assert after[0] == f"# {HUB_COMMENT}"

        code, out, _err = _run(hub, monkeypatch, capsys, "assign")

        assert code == 0
        assert out.startswith("Nothing to assign")

    def test_one_port_in_flow_style_still_declines_the_file_and_writes_nothing(
        self, hub: Path, monkeypatch, capsys
    ) -> None:
        path = stored_path(hub, "swc", "Hub", **GROUP)
        block = "- name: p0\n  direction: provide\n  interface: ISpeed\n"
        text = path.read_text(encoding="utf-8")
        assert block in text
        path.write_text(
            text.replace(block, "- {name: p0, direction: provide, interface: ISpeed}\n"), encoding="utf-8", newline="\n"
        )
        tree = _model(hub)

        code, _out, err = _run(hub, monkeypatch, capsys, "assign")

        assert code == 1
        assert "swc:Hub" in err and "written whole" in err
        assert _model(hub) == tree
        assert str(hub) not in err


class TestRenew:
    def test_the_named_element_yields_and_the_other_holder_keeps_its_own(
        self, project: Path, monkeypatch, capsys
    ) -> None:
        held = read(project, "swc", "Ctl")["uuid"]
        _share(project, "Twin", held, lambda document: document)

        code, out, _err = _run(project, monkeypatch, capsys, "renew", "--element", "swc:Ctl")

        assert code == 0
        assert read(project, "swc", "Twin")["uuid"] == held
        assert read(project, "swc", "Ctl")["uuid"] not in (held, None)
        assert "Renewed 1 UUID(s) in 1 element(s):" in out and "swc:Ctl" in out
        assert _check_model(project, monkeypatch, capsys) == 0

    def test_two_spellings_of_one_uuid_are_repaired(self, project: Path, monkeypatch, capsys) -> None:
        held = read(project, "swc", "Ctl")["uuid"]
        _share(project, "Twin", f"DCE:{held.upper()}", lambda document: document)

        code, out, _err = _run(project, monkeypatch, capsys, "renew", "--element", "swc:Twin")

        assert code == 0
        assert "Renewed 1 UUID(s) in 1 element(s):" in out and "swc:Twin" in out
        assert read(project, "swc", "Ctl")["uuid"] == held
        assert read(project, "swc", "Twin")["uuid"] not in (held, f"DCE:{held.upper()}", None)
        assert _check_model(project, monkeypatch, capsys) == 0

    def test_three_holders_are_repaired_by_one_run(self, project: Path, monkeypatch, capsys) -> None:
        ctl = read(project, "swc", "Ctl")
        _share(project, "Twin", ctl["uuid"], lambda document: document)
        _share(project, "Twin", ctl["uuid"], lambda document: document["ports"][0])

        code, out, _err = _run(project, monkeypatch, capsys, "renew")

        assert code == 0
        twin = read(project, "swc", "Twin")
        assert read(project, "swc", "Ctl")["uuid"] == ctl["uuid"]
        assert len({ctl["uuid"], twin["uuid"], twin["ports"][0]["uuid"]}) == 3
        assert "Renewed 2 UUID(s) in 1 element(s):" in out
        assert _check_model(project, monkeypatch, capsys) == 0

    def test_two_unrelated_pairs_are_both_repaired(self, project: Path, monkeypatch, capsys) -> None:
        ctl = read(project, "swc", "Ctl")
        _share(project, "Twin", ctl["uuid"], lambda document: document)
        _share(project, "Twin", ctl["runnables"][0]["uuid"], lambda document: document["runnables"][0])

        code, _out, _err = _run(project, monkeypatch, capsys, "renew")

        assert code == 0
        assert _uuids(read(project, "swc", "Ctl")) == _uuids(ctl)
        assert _check_model(project, monkeypatch, capsys) == 0

    def test_two_equal_events_holding_one_uuid_are_repaired(self, project: Path, monkeypatch, capsys) -> None:
        events = read(project, "swc", "Ctl")["runnables"][0]["events"]
        _share(project, "Ctl", events[0]["uuid"], lambda document: document["runnables"][0]["events"][1])

        code, _out, _err = _run(project, monkeypatch, capsys, "renew")

        assert code == 0
        renewed = read(project, "swc", "Ctl")["runnables"][0]["events"]
        assert renewed[0]["uuid"] == events[0]["uuid"] != renewed[1]["uuid"]
        assert _check_model(project, monkeypatch, capsys) == 0

    @pytest.mark.parametrize(("line", "old"), [("uuid: old value\n", "old value"), ("uuid: old # kept\n", "old")])
    def test_a_uuid_line_holding_a_space_or_a_comment_is_repaired_on_its_line(
        self, project: Path, monkeypatch, capsys, line: str, old: str
    ) -> None:
        """Both components hold one UUID written by hand; only Ctl's value changes, its comment and layout kept."""
        for name in ("Ctl", "Twin"):
            path = stored_path(project, "swc", name, **GROUP)
            held = f"uuid: {read(project, 'swc', name)['uuid']}\n"
            text = path.read_text(encoding="utf-8")
            assert text.count(held) == 1
            path.write_text(text.replace(held, line), encoding="utf-8", newline="\n")
        ctl = stored_path(project, "swc", "Ctl", **GROUP)
        before = ctl.read_text(encoding="utf-8").splitlines(keepends=True)
        twin = _model(project)["swc/body/Twin.yaml"]

        code, out, err = _run(project, monkeypatch, capsys, "renew", "--element", "swc:Ctl")

        assert (code, err) == (0, ""), err
        assert "Renewed 1 UUID(s) in 1 element(s):" in out
        after = ctl.read_text(encoding="utf-8").splitlines(keepends=True)
        changed = [(old, new) for old, new in zip(before, after, strict=True) if old != new]
        renewed = read(project, "swc", "Ctl")["uuid"]
        assert changed == [(line, line.replace(old, renewed))]
        assert _model(project)["swc/body/Twin.yaml"] == twin
        assert _check_model(project, monkeypatch, capsys) == 0

    def test_a_uuid_led_list_item_is_repaired_on_its_dash_line(self, project: Path, monkeypatch, capsys) -> None:
        """A port whose ``uuid`` is the first key, on the item's dash line, keeps its dash and indentation."""
        held = _uuid_led_port(project)
        path = stored_path(project, "swc", "Ctl", **GROUP)
        before = path.read_text(encoding="utf-8").splitlines(keepends=True)
        twin = _model(project)["swc/body/Twin.yaml"]

        code, out, err = _run(project, monkeypatch, capsys, "renew", "--element", "swc:Ctl")

        assert (code, err) == (0, ""), err
        assert "Renewed 1 UUID(s) in 1 element(s):" in out
        after = path.read_text(encoding="utf-8").splitlines(keepends=True)
        changed = [(old, new) for old, new in zip(before, after, strict=True) if old != new]
        renewed = read(project, "swc", "Ctl")["ports"][0]["uuid"]
        assert renewed != held
        assert changed == [(f"- uuid: {held}\n", f"- uuid: {renewed}\n")]
        assert _model(project)["swc/body/Twin.yaml"] == twin
        assert _check_model(project, monkeypatch, capsys) == 0

    def test_no_duplicate_writes_nothing(self, project: Path, monkeypatch, capsys) -> None:
        tree = _model(project)

        code, out, _err = _run(project, monkeypatch, capsys, "renew")

        assert code == 0
        assert out.startswith("Nothing to renew")
        assert (_model(project), _audit(project)) == (tree, [])


class TestTheEngineRoundTrip:
    def test_an_events_update_yields_entries_at_each_occurrences_uuid_and_is_approved(
        self, project: Path, monkeypatch, capsys
    ) -> None:
        _edit(
            project,
            "swc",
            "Ctl",
            lambda document: [event.pop("uuid") for event in document["runnables"][0]["events"]],
            **GROUP,
        )
        proposals: list[ChangeSetProposal] = []
        boundary = uuid_command.uuid_boundary

        def capturing(
            named: set[tuple[str, str]], declined: list[str], action: str
        ) -> Callable[[ChangeSetProposal], Any]:
            review = boundary(named, declined, action)
            return lambda proposal: proposals.append(proposal) or review(proposal)

        monkeypatch.setattr(uuid_command, "uuid_boundary", capturing)

        code, _out, _err = _run(project, monkeypatch, capsys, "assign")

        assert code == 0
        (proposal,) = proposals
        paths = [entry.address.to_json()["path"] for entry in proposal.delta]
        assert len(paths) == 2
        for path in paths:
            assert path[:3] == EVENTS and "member" in path[3] and path[4:] == [{"field": "uuid"}]

    def test_a_model_changed_while_it_was_read_exits_1(self, project: Path, monkeypatch, capsys) -> None:
        _stripped(project, "Ctl")
        holders = uuid_command.model_holders

        def changing(view: Any, registry: Any) -> Any:
            yield from holders(view, registry)
            _edit(project, "interfaces", "ISpeed", lambda document: document.update(description="edited"))

        monkeypatch.setattr(uuid_command, "model_holders", changing)
        code, _out, err = _run(project, monkeypatch, capsys, "assign")

        assert code == 1
        assert "changed while it was read" in err
        assert _audit(project) == []
        assert read(project, "swc", "Ctl")["uuid"] is None


def _plan_with(monkeypatch: pytest.MonkeyPatch, extra: dict[str, Any], *, named: bool, action: str = "assign") -> None:
    """Make *action*'s plan carry *extra* too, the element it names among the named ones when *named*."""
    planned = getattr(uuid_command, f"{action}_plan")

    def plan(model: Any, element: Any, *, dry_run: bool) -> Any:
        result = planned(model, element, dry_run=dry_run)
        result.operations.append(extra)
        if named:
            result.named.add((extra["address"]["layer"], extra["address"]["element"]))
        return result

    monkeypatch.setattr(uuid_command, f"{action}_plan", plan)


class TestTheBoundary:
    def test_a_field_other_than_uuid_is_declined_and_nothing_written(self, project: Path, monkeypatch, capsys) -> None:
        _stripped(project, "Ctl")
        tree = _model(project)
        address = {"layer": "swc", "element": "Ctl", "path": [{"field": "description"}]}
        _plan_with(monkeypatch, {"operation": "update", "address": address, "value": "x"}, named=True)

        code, _out, err = _run(project, monkeypatch, capsys, "assign")

        assert code == 1
        assert "beyond a `uuid` field" in err and "Nothing was written" in err
        assert _model(project) == tree

    def test_a_value_key_named_uuid_inside_free_data_is_declined(
        self, tmp_path: Path, fixed_uuids: list[str], monkeypatch, capsys
    ) -> None:
        """A record value's key named ``uuid`` is data, not the declared field, though its address ends in ``uuid``."""
        frame = {"name": "Frame", "kind": "implementation_record", "elements": [{"name": "uuid", "type": "float32"}]}
        variable = {"name": "V", "access": "explicit", "implementation_type": "Frame", "init": {"uuid": 1}}
        commit_on_scaffold(
            tmp_path / "model",
            *float32_types(),
            create(layer_of("implementation_record"), "Frame", frame),
            create("swc", "Ctl", application_component("Ctl", variables=[variable])),
            create("swc", "Twin", application_component("Twin")),
        )
        _share(tmp_path, "Twin", read(tmp_path, "swc", "Ctl")["uuid"], lambda document: document)
        tree = _model(tmp_path)
        init = [{"field": "variables"}, {"member": "V"}, {"field": "init"}]
        extra = {
            "operation": "update",
            "address": {"layer": "swc", "element": "Ctl", "path": init},
            "value": {"uuid": 2},
        }
        _plan_with(monkeypatch, extra, named=True, action="renew")

        code, _out, err = _run(tmp_path, monkeypatch, capsys, "renew")

        assert code == 1
        assert "swc:Ctl beyond a `uuid` field" in err and "Nothing was written" in err
        assert _model(tmp_path) == tree

    def test_assign_replacing_a_held_uuid_is_declined_and_nothing_written(
        self, project: Path, monkeypatch, capsys
    ) -> None:
        """A planner that read a held value as none, forced: the one replacement the engine admits is a duplicate's."""
        _stripped(project, "ISpeed")
        _share(project, "Twin", read(project, "swc", "Ctl")["uuid"], lambda document: document)
        tree = _model(project)
        monkeypatch.setattr(uuid_command, "_refuse_duplicates", lambda model: None)
        address = {"layer": "swc", "element": "Twin", "path": [{"field": "uuid"}]}
        _plan_with(monkeypatch, {"operation": "update", "address": address, "value": fixed_uuid(900)}, named=True)

        code, _out, err = _run(project, monkeypatch, capsys, "assign")

        assert code == 1
        assert "would replace the held `uuid` of swc:Twin" in err and "Nothing was written" in err
        assert _model(project) == tree

    def test_renew_adding_a_uuid_where_none_was_held_is_declined_and_nothing_written(
        self, project: Path, monkeypatch, capsys
    ) -> None:
        """A planner that gave an empty field a value, forced: ``renew`` only replaces a value another holds too."""
        _stripped(project, "ISpeed")
        _share(project, "Twin", read(project, "swc", "Ctl")["uuid"], lambda document: document)
        tree = _model(project)
        address = {"layer": "interfaces", "element": "ISpeed", "path": [{"field": "uuid"}]}
        _plan_with(
            monkeypatch,
            {"operation": "update", "address": address, "value": fixed_uuid(900)},
            named=True,
            action="renew",
        )

        code, _out, err = _run(project, monkeypatch, capsys, "renew")

        assert code == 1
        assert "would add a `uuid` to interfaces:ISpeed" in err and "Nothing was written" in err
        assert _model(project) == tree

    @pytest.mark.parametrize("side", ["before", "after"])
    def test_a_file_created_or_removed_is_declined_and_nothing_written(
        self, project: Path, monkeypatch, capsys, side: str
    ) -> None:
        """A staged file with no text before (created) or after (removed), forced: no ``uuid`` plan stages one."""
        _stripped(project, "Ctl")
        tree = _model(project)
        boundary = uuid_command.uuid_boundary

        def forcing(
            named: set[tuple[str, str]], declined: list[str], action: str
        ) -> Callable[[ChangeSetProposal], Any]:
            review = boundary(named, declined, action)

            def emptied(proposal: ChangeSetProposal) -> Any:
                first, *rest = proposal.texts
                return review(dataclasses.replace(proposal, texts=(dataclasses.replace(first, **{side: None}), *rest)))

            return emptied

        monkeypatch.setattr(uuid_command, "uuid_boundary", forcing)

        code, _out, err = _run(project, monkeypatch, capsys, "assign")

        assert code == 1
        assert "the file of swc:Ctl would be created or removed" in err and "Nothing was written" in err
        assert _model(project) == tree

    def test_an_element_the_command_did_not_name_is_declined(self, project: Path, monkeypatch, capsys) -> None:
        _stripped(project, "Ctl", "ISpeed")
        tree = _model(project)
        address = {"layer": "interfaces", "element": "ISpeed", "path": [{"field": "uuid"}]}
        monkeypatch.setattr(uuid_command, "assign_plan", _only_ctl(uuid_command.assign_plan))
        _plan_with(monkeypatch, {"operation": "update", "address": address, "value": "DCE:x"}, named=False)

        code, _out, err = _run(project, monkeypatch, capsys, "assign")

        assert code == 1
        assert "interfaces:ISpeed, which the command did not name" in err
        assert _model(project) == tree

    def test_a_file_written_whole_is_declined_naming_the_element(self, project: Path, monkeypatch, capsys) -> None:
        path = stored_path(project, "interfaces", "ISpeed")
        document = without_uuids(load_yaml_document(path.read_text(encoding="utf-8")))
        path.write_text(yaml.safe_dump(document, default_flow_style=True), encoding="utf-8", newline="\n")
        tree = _model(project)

        code, _out, err = _run(project, monkeypatch, capsys, "assign")

        assert code == 1
        assert "interfaces:ISpeed" in err and "written whole" in err
        assert _model(project) == tree
        assert str(project) not in err

    def test_a_line_edit_losing_a_comment_is_declined_naming_the_element(
        self, project: Path, monkeypatch, capsys
    ) -> None:
        """An engine-written file given a commented flow list of events by hand: the file would be written whole."""
        _edit(
            project,
            "swc",
            "Ctl",
            lambda document: [event.pop("uuid") for event in document["runnables"][0]["events"]],
            **GROUP,
        )
        path = stored_path(project, "swc", "Ctl", **GROUP)
        block = "  events:\n  - type: timing\n    period: 0.01\n  - type: timing\n    period: 0.01\n"
        flow = "  events: [\n    {type: timing, period: 0.01},  # the first event\n    {type: timing, period: 0.01}]\n"
        text = path.read_text(encoding="utf-8")
        assert block in text
        path.write_text(text.replace(block, flow), encoding="utf-8", newline="\n")
        tree = _model(project)

        code, _out, err = _run(project, monkeypatch, capsys, "assign")

        assert code == 1
        assert "the file of swc:Ctl cannot be edited line by line and would be written whole" in err
        assert "Nothing was written" in err
        assert _model(project) == tree
        assert str(project) not in err

    def test_a_uuid_line_whose_comment_changes_is_declined(self, project: Path, monkeypatch, capsys) -> None:
        """Only the value of a held ``uuid`` line may change: the same proposal with its comment edited is declined."""
        held = read(project, "swc", "Ctl")["uuid"]
        _share(project, "Twin", held, lambda document: document)
        path = stored_path(project, "swc", "Ctl", **GROUP)
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace(f"uuid: {held}\n", f"uuid: {held} # kept\n"), encoding="utf-8", newline="\n")
        proposals: list[ChangeSetProposal] = []
        boundary = uuid_command.uuid_boundary
        monkeypatch.setattr(
            uuid_command,
            "uuid_boundary",
            lambda named, declined, action: (
                lambda proposal: proposals.append(proposal) or boundary(named, declined, action)(proposal)
            ),
        )
        code, _out, _err = _run(project, monkeypatch, capsys, "renew", "--element", "swc:Ctl")
        (staged,) = proposals[0].texts
        assert code == 0
        assert staged.after is not None and " # kept\n" in staged.after

        edited = dataclasses.replace(staged, after=staged.after.replace(" # kept\n", " # changed\n"))
        proposal = dataclasses.replace(proposals[0], texts=(edited,))

        reason = uuid_command.decline_reason(proposal, {("swc", "Ctl")}, "renew")
        assert reason is not None and "swc:Ctl would change beyond its `uuid` lines" in reason

    def test_a_dash_line_whose_dash_moves_is_declined_naming_the_line(self, project: Path, monkeypatch, capsys) -> None:
        """A held ``uuid`` on an item's dash line keeps its dash: the same proposal with the dash moved is declined."""
        _uuid_led_port(project)
        before = stored_path(project, "swc", "Ctl", **GROUP).read_text(encoding="utf-8").splitlines()
        proposals: list[ChangeSetProposal] = []
        boundary = uuid_command.uuid_boundary
        monkeypatch.setattr(
            uuid_command,
            "uuid_boundary",
            lambda named, declined, action: (
                lambda proposal: proposals.append(proposal) or boundary(named, declined, action)(proposal)
            ),
        )
        code, _out, _err = _run(project, monkeypatch, capsys, "renew", "--element", "swc:Ctl")
        (staged,) = proposals[0].texts
        assert code == 0
        assert staged.after is not None and "\n- uuid: " in staged.after

        edited = dataclasses.replace(staged, after=staged.after.replace("\n- uuid: ", "\n-  uuid: "))
        proposal = dataclasses.replace(proposals[0], texts=(edited,))

        reason = uuid_command.decline_reason(proposal, {("swc", "Ctl")}, "renew")
        line = next(number for number, text in enumerate(before, 1) if text.startswith("- uuid: "))
        assert reason is not None and f"swc:Ctl would change beyond its `uuid` lines at its line {line}," in reason
        assert "block style" not in reason and str(project) not in reason

    def test_a_safety_change_is_declined(self, project: Path, monkeypatch, capsys) -> None:
        proposals: list[ChangeSetProposal] = []
        boundary = uuid_command.uuid_boundary
        monkeypatch.setattr(
            uuid_command,
            "uuid_boundary",
            lambda named, declined, action: (
                lambda proposal: proposals.append(proposal) or boundary(named, declined, action)(proposal)
            ),
        )
        _stripped(project, "Ctl")
        _run(project, monkeypatch, capsys, "assign")
        change = SafetyChange(SafetyChangeKind.DELETE_RESOURCE, "RAM0", "", "RAM0", None)
        proposal = dataclasses.replace(proposals[0], safety=SafetyVerdict("change_set", (change,)))

        assert uuid_command.decline_reason(proposals[0], {("swc", "Ctl")}, "assign") is None
        reason = uuid_command.decline_reason(proposal, {("swc", "Ctl")}, "assign")
        assert reason == "the change set carries a safety change"
        decision = uuid_command.uuid_boundary({("swc", "Ctl")}, [], "assign")(proposal)
        assert (decision.approved, decision.safety_approved) == (False, False)

    def test_an_approval_answers_safety_no_and_is_recorded_as_cli_uuid(
        self, project: Path, monkeypatch, capsys
    ) -> None:
        _stripped(project, "Ctl")

        code, _out, _err = _run(project, monkeypatch, capsys, "assign")

        assert code == 0
        (approved,) = [entry for entry in _audit(project) if entry["operation"] == CHANGE_SET_APPROVED]
        assert approved["args"]["channel"] == "cli-uuid"
        assert approved["args"]["decision"] == "approved"
        assert approved["args"]["safety_decision"] == "not-applicable"


def _only_ctl(planned: Callable[..., Any]) -> Callable[..., Any]:
    def plan(model: Any, element: Any, *, dry_run: bool) -> Any:
        return planned(model, ("swc", "Ctl"), dry_run=dry_run)

    return plan


class TestTheRefusals:
    def test_a_stale_baseline_exits_1(self, project: Path, monkeypatch, capsys) -> None:
        _stripped(project, "Ctl")
        handle = engine.handle_request
        reached: list[bool] = []

        def late(request: Any, **kwargs: Any) -> Any:
            reached.append(True)
            _edit(project, "interfaces", "ISpeed", lambda document: document.update(description="edited"))
            return handle(request, **kwargs)

        # The command imports the engine when it runs, so the name is looked up on the engine's module.
        monkeypatch.setattr(engine, "handle_request", late)
        code, _out, err = _run(project, monkeypatch, capsys, "assign")

        assert reached == [True]
        assert code == 1
        assert "stale-baseline" in err and "Run it again" in err
        assert read(project, "swc", "Ctl")["uuid"] is None

    def test_a_change_the_staging_copy_caught_and_the_model_then_undid_exits_1(
        self, project: Path, monkeypatch, capsys
    ) -> None:
        """A named element's file changed while the engine copied the model and restored before the commit.

        Both baseline tokens describe the restored model, so only the copy can tell that the change set was staged
        over the changed file; committing it would write that change without review.
        """
        _stripped(project, "Ctl")
        path = stored_path(project, "swc", "Ctl", **GROUP)
        restored = path.read_bytes()
        copy = session_mod._copy_model_tree
        copied: list[bool] = []

        def racing_copy(source: str, destination: str) -> None:
            copied.append(True)
            path.write_bytes(restored + b"description: changed while copied\n")
            copy(source, destination)
            path.write_bytes(restored)

        monkeypatch.setattr(session_mod, "_copy_model_tree", racing_copy)
        tree = _model(project)
        code, _out, err = _run(project, monkeypatch, capsys, "assign")

        assert copied == [True]
        assert code == 1
        assert "stale-baseline" in err and "nothing was written" in err
        assert _model(project) == tree

    @pytest.mark.parametrize(
        ("element", "words"),
        [("swc:Nobody", "holds no element 'Nobody'"), ("nolayer:X", "the layer 'nolayer'")],
    )
    def test_an_unknown_element_or_layer_exits_1(self, project: Path, monkeypatch, capsys, element, words) -> None:
        code, _out, err = _run(project, monkeypatch, capsys, "assign", "--element", element)

        assert code == 1
        assert words in err
        assert str(project) not in err

    def test_a_malformed_element_is_a_usage_error(self, project: Path, monkeypatch, capsys) -> None:
        code, _out, _err = _run(project, monkeypatch, capsys, "assign", "--element", "Ctl")

        assert code == 2

    def test_an_unreadable_project_exits_1_naming_no_path(self, tmp_path: Path, monkeypatch, capsys) -> None:
        code, _out, err = _run(tmp_path / "absent", monkeypatch, capsys, "assign")

        assert code == 1
        assert err.startswith("Error: the project could not be read")
        assert str(tmp_path) not in err

    def test_an_unreadable_model_file_exits_1_naming_no_path(self, project: Path, monkeypatch, capsys) -> None:
        stored_path(project, "swc", "Ctl", **GROUP).write_text("name: [\n", encoding="utf-8", newline="\n")

        code, _out, err = _run(project, monkeypatch, capsys, "assign")

        assert code == 1
        assert str(project) not in err

    @pytest.mark.parametrize("argv", [("assign",), ("assign", "--dry-run"), ("renew",), ("renew", "--dry-run")])
    def test_a_broken_file_of_a_layer_holding_no_uuid_exits_1_and_writes_nothing(
        self, project: Path, monkeypatch, capsys, argv: tuple[str, ...]
    ) -> None:
        """The whole model is read, not only the layers declaring ``uuid``: a broken file of another refuses.

        ``assign`` has a value to write, ``renew`` none, so both a run that would write and one that would not are held.
        """
        _stripped(project, "Ctl")
        stored_path(project, "requirements", "REQ-1").write_text("id: [\n", encoding="utf-8", newline="\n")
        tree = _model(project)

        code, out, err = _run(project, monkeypatch, capsys, *argv)

        assert code == 1
        assert err.startswith("Error: ") and "requirement" in err
        assert "Would" not in out and "Nothing to" not in out
        assert str(project) not in err
        assert _model(project) == tree

    def test_a_pin_mismatch_refuses(self, project: Path, monkeypatch, capsys) -> None:
        manifest = project / "swcraft.yaml"
        text = manifest.read_text(encoding="utf-8")
        manifest.write_text(text + "toolchain_version: 0.0.1\n", encoding="utf-8", newline="\n")
        assert __version__ != "0.0.1"
        _stripped(project, "Ctl")
        tree = _model(project)

        code, _out, err = _run(project, monkeypatch, capsys, "assign")

        assert code == 1
        assert "toolchain_version" in err
        assert _model(project) == tree
