"""``rule:identity.duplicate-uuid`` and the ``uuid`` arm of ``rule:text.xml-unrepresentable-character``.

Each model is committed through the editing engine and then broken by hand, as a user editing a file would: no
write path produces two holders of one UUID or a UUID holding U+0001.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from engine_model import layer_of, stored_path
from swcraft_tools.diagnostics import Subject, field_step, member_step
from swcraft_tools.validator import check_cross_layer_consistency
from swcraft_tools.writer.arxml_generation.document import generate_arxml
from swcraft_tools.yaml_load import load_yaml_document
from uuid_model_support import EMITTED, MODEL_ONLY, every_uuid_kind_model, stated_uuid, uuid_kind_ids

DUPLICATE = "identity.duplicate-uuid"
TEXT = "text.xml-unrepresentable-character"

#: The swc layer's placement: the group directory :func:`engine_model.application_component` files a component in.
_GROUP = {"group": "body"}


@pytest.fixture
def model(tmp_path: Path) -> Path:
    return every_uuid_kind_model(tmp_path / "model")


def _edit(model: Path, kind: str, name: str, change: Callable[[dict[str, Any]], object]) -> None:
    """Apply *change* to the stored document of the element *name* of *kind*'s layer, by hand."""
    layer = layer_of(kind)
    path = stored_path(model.parent, layer, name, **(_GROUP if layer == layer_of("swc") else {}))
    document = load_yaml_document(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")


def _findings(model: Path, rule: str) -> list[Any]:
    return [record for record in check_cross_layer_consistency(model).records if record.rule == rule]


def _refused(model: Path, rule: str) -> None:
    """``generate arxml`` refuses the model under *rule* and writes nothing."""
    output = model.parent / "out" / "model.arxml"
    with pytest.raises(ValueError, match=f"rule:{rule}"):
        generate_arxml(str(model), str(output))
    assert not output.parent.exists()


#: The value each kind's element or member states; the engine mints the rest.
_STATED = frozenset(stated_uuid(kind_id) for kind_id in (*EMITTED, *MODEL_ONLY))
_PROVIDER = stated_uuid("kind:swc.swc")
_PORT = stated_uuid("kind:swc.port")


def test_a_model_without_duplicates_gives_no_finding(model: Path) -> None:
    assert _findings(model, DUPLICATE) == []


def test_a_duplicate_across_two_layers_gives_one_finding_per_holder(model: Path) -> None:
    _edit(model, "client_server", "IServer", lambda document: document.update(uuid=_PROVIDER))

    findings = _findings(model, DUPLICATE)

    assert [finding.subjects for finding in findings] == [
        (Subject(layer_of("swc"), "Provider"),),
        (Subject(layer_of("client_server"), "IServer"),),
    ]
    assert "Element 'IServer' of layer `interfaces`" in findings[0].message
    assert "Element 'Provider' of layer `swc`" in findings[1].message
    assert all("`swcraft uuid renew`" in finding.message for finding in findings)
    for finding in findings:
        assert str(model) not in finding.message
        assert ".yaml" not in finding.message
    _refused(model, DUPLICATE)


@pytest.mark.parametrize("respell", [str.upper, lambda value: f"DCE:{value}", lambda value: f"dce:{value.upper()}"])
def test_another_spelling_of_one_uuid_is_a_duplicate(model: Path, respell: Callable[[str], str]) -> None:
    uuid = "1b4e28ba-2fa1-11d2-883f-0016d3cca427"
    _edit(model, "swc", "Provider", lambda document: document.update(uuid=uuid))
    _edit(model, "client_server", "IServer", lambda document: document.update(uuid=respell(uuid)))

    assert [finding.subjects[0].element for finding in _findings(model, DUPLICATE)] == ["Provider", "IServer"]
    _refused(model, DUPLICATE)


def test_a_task_s_uuid_copied_onto_a_component_is_a_duplicate_the_writer_refuses(model: Path) -> None:
    """A task's UUID reaches no ARXML, yet the writer judges it with every other holder, as ``check-model`` does."""
    _edit(model, "swc", "Provider", lambda document: document.update(uuid=stated_uuid("kind:tasks.task")))

    assert [finding.subjects[0].element for finding in _findings(model, DUPLICATE)] == ["Provider", "Task_10ms"]
    _refused(model, DUPLICATE)


def test_a_value_outside_the_uuid_form_is_compared_exactly(model: Path) -> None:
    _edit(model, "swc", "Provider", lambda document: document.update(uuid="XYZ:abc"))
    _edit(model, "client_server", "IServer", lambda document: document.update(uuid="XYZ:ABC"))

    assert _findings(model, DUPLICATE) == []


def test_deleting_the_copy_s_uuid_line_by_hand_repairs_the_duplicate_and_mints_nothing(model: Path) -> None:
    _edit(model, "client_server", "IServer", lambda document: document.update(uuid=_PROVIDER))
    _edit(model, "client_server", "IServer", lambda document: document.pop("uuid"))

    assert _findings(model, DUPLICATE) == []
    output = model.parent / "out" / "model.arxml"
    generate_arxml(str(model), str(output))
    written = output.read_text(encoding="utf-8")
    assert written.count(f'UUID="{_PROVIDER}"') == 1
    path = stored_path(model.parent, layer_of("client_server"), "IServer")
    assert "uuid" not in load_yaml_document(path.read_text(encoding="utf-8"))


def test_a_duplicate_across_two_members_of_one_element(model: Path) -> None:
    def second_port(document: dict[str, Any]) -> None:
        document["ports"][1]["uuid"] = _PORT

    _edit(model, "swc", "Provider", second_port)

    findings = _findings(model, DUPLICATE)

    ports = Subject(layer_of("swc"), "Provider").at(field_step("ports"))
    assert [finding.subjects for finding in findings] == [
        (ports.at(member_step("pData")),),
        (ports.at(member_step("pServer")),),
    ]
    assert "port 'pServer'" in findings[0].message
    assert "port 'pData'" in findings[1].message
    _refused(model, DUPLICATE)


def test_three_holders_give_three_findings_each_naming_the_other_two(model: Path) -> None:
    _edit(model, "client_server", "IServer", lambda document: document.update(uuid=_PROVIDER))
    _edit(model, "swc", "Consumer", lambda document: document.update(uuid=_PROVIDER))

    findings = _findings(model, DUPLICATE)

    names = {"Provider", "Consumer", "IServer"}
    assert [finding.subjects[0].element for finding in findings] == ["Consumer", "Provider", "IServer"]
    for finding in findings:
        holder = finding.subjects[0].element
        assert all(f"Element '{other}'" in finding.message for other in names - {holder})


def test_a_uuid_holding_a_control_character_is_the_text_rule(model: Path) -> None:
    _edit(model, "client_server", "IServer", lambda document: document.update(uuid="bad\x01uuid"))

    findings = _findings(model, TEXT)

    assert [finding.subjects for finding in findings] == [
        (Subject(layer_of("client_server"), "IServer").at(field_step("uuid")),)
    ]
    assert "U+0001" in findings[0].message
    _refused(model, TEXT)


def _spoiled(node: Any) -> None:
    """Append U+0001 to every stated ``uuid`` *node* holds, at any depth; a minted one is left as it is."""
    if isinstance(node, dict):
        if node.get("uuid") in _STATED:
            node["uuid"] += "\x01"
        for value in node.values():
            _spoiled(value)
    elif isinstance(node, list):
        for value in node:
            _spoiled(value)


def test_every_kind_s_uuid_is_judged_by_the_text_rule(model: Path) -> None:
    """One finding per stated UUID, each at its holder's ``uuid``: every kind declaring the field is reached."""
    for path in sorted(model.rglob("*.yaml"), key=lambda each: each.as_posix()):
        document = load_yaml_document(path.read_text(encoding="utf-8"))
        _spoiled(document)
        path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")

    findings = _findings(model, TEXT)

    assert len(findings) == len(uuid_kind_ids())
    assert {finding.subjects[0].path[-1] for finding in findings} == {field_step("uuid")}
    assert _findings(model, DUPLICATE) == []
