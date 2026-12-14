"""An integer no text form can carry is a ``schema-violation`` at its field, never an uncaught exception."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import editing_vector_fixtures as fixtures
import engine_model
import pytest
from swcraft_tools.editing.engine import handle_request
from swcraft_tools.editing.protocol import REST_AS_HELD
from swcraft_tools.editing.staging import baseline_token

#: One digit past the interpreter's limit on converting an ``int`` to text, which YAML and JSON both need.
TOO_LONG = 10 ** sys.get_int_max_str_digits()
#: The longest integer the limit lets through.
LONGEST = TOO_LONG - 1


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return fixtures.build_fixture(tmp_path / "project", "read-swc-element")


def _tree(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def _change_set(project: Path, *operations: dict[str, Any]) -> dict[str, Any]:
    request = {
        "operation": "change_set",
        "baseline": baseline_token(project / "model"),
        "intent": "a test change set",
        "operations": list(operations),
    }
    return handle_request(request, project=project)


_PRIORITY = {"layer": "tasks", "element": "Task_10ms", "path": [{"field": "priority"}]}


def test_an_update_to_an_unwritable_integer_is_a_schema_violation(project: Path) -> None:
    before = _tree(project / "model")
    response = _change_set(project, {"operation": "update", "address": _PRIORITY, "value": TOO_LONG})
    assert response["error"] == "schema-violation"
    assert response["addresses"] == [_PRIORITY]
    assert _tree(project / "model") == before


def test_a_create_holding_one_is_refused_at_its_field(project: Path) -> None:
    task = {
        "name": "Task_20ms",
        "period": 0.02,
        "priority": TOO_LONG,
        "partition": "PARTITION0",
        "runnables": [],
    }
    response = _change_set(
        project, {"operation": "create", "address": {"layer": "tasks", "element": "Task_20ms"}, "value": task}
    )
    assert response["error"] == "schema-violation"
    assert response["addresses"] == [{"layer": "tasks", "element": "Task_20ms", "path": [{"field": "priority"}]}]


_RUNNABLES = {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "runnables"}]}


def _runnable_field(*steps: dict[str, Any]) -> dict[str, Any]:
    return {**_RUNNABLES, "path": [*_RUNNABLES["path"], {"member": "ExampleRun"}, *steps]}


_LONG_EVENT = {"type": "timing", "period": TOO_LONG}


@pytest.mark.parametrize(
    ("verb", "address", "value", "replaces_fields"),
    [
        pytest.param(
            "update",
            _runnable_field({"field": "events"}),
            [{"type": "timing", "period": 0.01}, _LONG_EVENT],
            True,
            id="an-event-added-to-the-list",
        ),
        pytest.param("update", _RUNNABLES, [{"name": TOO_LONG}], True, id="a-member-of-another-identity"),
        pytest.param("update", _runnable_field(), {"name": TOO_LONG}, True, id="a-member-replaced"),
        pytest.param("update", _runnable_field({"field": "name"}), TOO_LONG, False, id="an-identity-field"),
        pytest.param("update", _runnable_field({"field": "events"}), [{"type": TOO_LONG}], True, id="a-discriminator"),
        pytest.param(
            "create",
            _runnable_field({"field": "events"}, {"member": {"type": "timing", "period": 1}}),
            _LONG_EVENT,
            False,
            id="a-member-created",
        ),
    ],
)
def test_one_in_what_a_refusal_would_name_is_refused_before_it_is_bound(
    project: Path, verb: str, address: dict[str, Any], value: Any, replaces_fields: bool
) -> None:
    """The refusals of the binding write the identity that was sent, which no text can hold here."""
    before = _tree(project / "model")
    response = _change_set(project, {"operation": verb, "address": address, "value": value})
    assert (response["error"], response["addresses"]) == ("schema-violation", [_RUNNABLES])
    assert (REST_AS_HELD in response["message"]) is replaces_fields
    assert _tree(project / "model") == before


@pytest.mark.parametrize("kind", [TOO_LONG, {"of": TOO_LONG}], ids=["is-one", "holds-one"])
def test_a_discriminator_of_a_created_element_is_refused_at_its_field(project: Path, kind: Any) -> None:
    address = {"layer": "interfaces", "element": "IWide"}
    response = _change_set(
        project, {"operation": "create", "address": address, "value": {"name": "IWide", "kind": kind}}
    )
    assert (response["error"], response["addresses"]) == (
        "schema-violation",
        [{**address, "path": [{"field": "kind"}]}],
    )


def test_an_init_value_of_an_updated_field_is_left_to_its_rule(project: Path) -> None:
    steps = [{"field": "data_elements"}, {"member": "value"}, {"field": "init"}]
    address = {"layer": "interfaces", "element": "IExample", "path": steps}
    response = _change_set(project, {"operation": "update", "address": address, "value": TOO_LONG})
    assert response["error"] == "consistency-violation", response


def test_the_longest_writable_integer_is_not_refused_for_its_length(project: Path) -> None:
    response = _change_set(project, {"operation": "update", "address": _PRIORITY, "value": LONGEST})
    assert response.get("error") != "schema-violation", response


def _interface(name: str, init: int) -> dict[str, Any]:
    return {
        "name": name,
        "kind": "sender_receiver",
        "data_elements": [{"name": "value", "implementation_type": "uint64", "init": init}],
    }


def test_an_init_value_is_left_to_its_rule_on_a_create(project: Path) -> None:
    """An ``init`` is judged by ``rule:interface.init-unwritable-integer``, so pass D answers in the rule's code."""
    before = _tree(project / "model")
    address = {"layer": "interfaces", "element": "IWide"}
    response = _change_set(project, {"operation": "create", "address": address, "value": _interface("IWide", TOO_LONG)})
    assert response["error"] == "consistency-violation", response
    assert "interface.init-unwritable-integer" in str(response)
    assert _tree(project / "model") == before


def test_an_init_value_on_a_rename_pair_is_left_to_its_rule(project: Path) -> None:
    """A remove and a create of the same value under a new name reach the rename detection; nothing raises there."""
    engine_model.commit(
        project,
        {
            "operation": "create",
            "address": {"layer": "interfaces", "element": "IWide"},
            "value": _interface("IWide", 1),
        },
    )
    before = _tree(project / "model")
    response = _change_set(
        project,
        {"operation": "remove", "address": {"layer": "interfaces", "element": "IWide"}},
        {
            "operation": "create",
            "address": {"layer": "interfaces", "element": "IWider"},
            "value": _interface("IWider", TOO_LONG),
        },
    )
    assert response["error"] == "consistency-violation", response
    assert _tree(project / "model") == before
