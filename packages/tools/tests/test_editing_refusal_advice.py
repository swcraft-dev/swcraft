"""A refusal that names the next action, and that action sent back through the engine.

The refusals: a ``create`` or a ``remove`` at a field, or of a disabled mode inside an event, an ``update`` inside an
object the element does not hold, an ``update`` of a whole collection that adds or drops an entry, takes away what
its change set created or states again what it removed, an ``update`` that leaves a collection out, a ``create`` at an
identity already held, a remove and a create at one identity, an unknown operation, and a ``remove`` that carries a
value. The other ``immutable-field`` texts are held the same way in ``test_editing_apply.py``, a ``uuid`` another
element or member holds in ``test_editing_uuid.py``.
Not reached: a rule about the values the advised action carries, which answers for itself.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

import editing_vector_fixtures as fixtures
import engine_model
import pytest
from repo_scripts import copy_agent_task_bench
from swcraft_tools.editing import registry as reg
from swcraft_tools.editing.apply import (
    IDENTITY_CONFLICT,
    IMMUTABLE_FIELD,
    SCHEMA_VIOLATION,
    UNKNOWN_FIELD,
)
from swcraft_tools.editing.audit import AUDIT_FILENAME, CHANGE_SET_REJECTED
from swcraft_tools.editing.engine import handle_request
from swcraft_tools.editing.passes import BROKEN_REFERENCE
from swcraft_tools.editing.protocol import EARLIER_CHANGES, REST_AS_HELD
from swcraft_tools.editing.refusal_advice import REST_OF_THE_CREATE


def _change_set(project: Path, operations: list[dict[str, Any]]) -> dict[str, Any]:
    return handle_request(
        {
            "operation": "change_set",
            "baseline": fixtures.current_baseline_token(project),
            "intent": "Follow the refusal's advice.",
            "operations": operations,
        },
        project=project,
    )


def _held(project: Path, address: dict[str, Any]) -> Any:
    return handle_request({"operation": "read", "address": address, "form": "full"}, project=project)["value"]


def _advised(message: str) -> tuple[str, list[Any]]:
    """The operation the refusal advises at the first path it names, and that path, both read back as written.

    The operation is the verb nearest before the path. A refusal that names no path is held to its opening words.
    """
    start = message.index("[{")
    verb = re.findall(r"\b(?:create|update|remove)\b", message[:start])[-1]
    return verb, json.JSONDecoder().raw_decode(message, start)[0]


def _opens_with_the_action(message: str, opening: str) -> None:
    """Hold a create-and-remove refusal to its order: what is to change, create, remove, and only then the rule."""
    places = [message.index(part) for part in (opening, "create ", "remove ", "in one change set", "never a field")]
    assert places == sorted(places) and places[0] == 0, message


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return fixtures.build_fixture(tmp_path / "project", "read-swc-element")


_SWC = {"layer": "swc", "element": "ExampleSWC"}
_CONSUMER_PORT = {
    "layer": "swc",
    "element": "ExampleConsumerSWC",
    "path": [{"field": "ports"}, {"member": "rIn"}],
}
_INTERFACE = {"layer": "interfaces", "element": "IExample"}
#: An application type without its optional ``range``, a linear method without its ``limits``, an ``enum`` without its
#: list.
_ENUM = {"layer": "application_types", "element": "Enum_T"}
_PLAIN_TYPE_CREATED = {
    "operation": "create",
    "address": {"layer": "application_types", "element": "Plain_T"},
    "value": {"name": "Plain_T", "kind": "application_type"},
}
_UNIT_CREATED = {
    "operation": "create",
    "address": {"layer": "units", "element": "Celsius"},
    "value": {"name": "Celsius"},
}
_METHOD_CREATED = {
    "operation": "create",
    "address": {"layer": "compu_methods", "element": "Scale"},
    "value": {"name": "Scale", "kind": "linear", "unit": "Celsius"},
}
_ENUM_CREATED = {
    "operation": "create",
    "address": _ENUM,
    "value": {"name": "Enum_T", "kind": "enum", "compu_method_ref": "/Methods/States"},
}


#: Another operation: what is left to send where the advice is to leave one out.
_OTHER = {
    "operation": "update",
    "address": {**_SWC, "path": [{"field": "description"}]},
    "value": "Another text",
}


def _below(address: dict[str, Any], *steps: dict[str, Any]) -> dict[str, Any]:
    return {**address, "path": [*address.get("path", []), *steps]}


def _field(address: dict[str, Any], *names: str) -> dict[str, Any]:
    return _below(address, *({"field": name} for name in names))


_TIMING_20MS = {"type": "timing", "period": 0.02}
_EVENTS = _below(_SWC, {"field": "runnables"}, {"member": "ExampleRun"}, {"field": "events"})
_EVENT = _below(_EVENTS, {"member": {"type": "timing", "period": 0.01}})


#: An element nothing refers to, so its rename is a create and a remove alone.
_UNREFERENCED = {"layer": "interfaces", "element": "IDiagnosticService"}


def _rename(project: Path) -> list[dict[str, Any]]:
    """The rename of :data:`_UNREFERENCED`, in the advised order."""
    value = {name: item for name, item in _held(project, _UNREFERENCED).items() if name != "uuid"}
    return [
        {
            "operation": "create",
            "address": {**_UNREFERENCED, "element": "IDiagnostics"},
            "value": {**value, "name": "IDiagnostics"},
        },
        {"operation": "remove", "address": _UNREFERENCED},
    ]


class TestAVerbAtAFieldSaysWhatReachesIt:
    """A ``create`` or a ``remove`` at a field is refused alike for every field, and opens with the next action.

    Each advice is sent back through the engine. Not reached: a rule about the advised values, which answers for itself.
    """

    @staticmethod
    def _refused(project: Path, verb: str, address: dict[str, Any], *given: dict[str, Any]) -> str:
        """The message *verb* at *address* gets after the operations *given*, its code, address and rule held."""
        stated = {"value": "anything"} if verb == "create" else {}
        refused = _change_set(project, [*given, {"operation": verb, "address": address, **stated}])
        assert (refused["response"], refused["error"], refused["addresses"]) == ("error", SCHEMA_VIOLATION, [address])
        assert refused["message"].endswith(
            f"; a {verb} names an element, a collection member or a map entry, never a field"
        )
        return refused["message"]

    @pytest.mark.parametrize(
        ("address", "placeholder", "step", "value"),
        [
            pytest.param(
                _field(_CONSUMER_PORT, "satisfies"),
                "<identity>",
                {"member": "REQ_EXAMPLE_001@1"},
                "REQ_EXAMPLE_001@1",
                id="an-empty-list",
            ),
            pytest.param(
                _field(_INTERFACE, "data_elements"),
                "<identity>",
                {"member": "speed"},
                {"name": "speed", "implementation_type": "float32"},
                id="a-list",
            ),
            pytest.param(_field(_CONSUMER_PORT, "measures"), "<key>", {"key": "value"}, "Checked.", id="a-map"),
        ],
    )
    def test_an_entry_is_created_and_removed_at_its_own_address(
        self, project: Path, address: dict[str, Any], placeholder: str, step: dict[str, Any], value: Any
    ) -> None:
        name = address["path"][-1]["field"]
        added = self._refused(project, "create", address)
        assert added.startswith(f"to add an entry to '{name}', create it at its own address, [{{")
        verb, path = _advised(added.replace(placeholder, json.dumps(next(iter(step.values())))))
        assert path == [*address["path"], step]
        create = {"operation": verb, "address": {**address, "path": path}, "value": value}
        assert _change_set(project, [create])["status"] == "staged"

        dropped = self._refused(project, "remove", address, create)
        assert dropped.startswith(f"to drop an entry of '{name}', remove it at its own address, [{{")
        advised = _advised(dropped.replace(placeholder, '"x"'))
        assert advised == ("remove", [*address["path"], {next(iter(step)): "x"}])
        assert ("the one that replaces it" in dropped) == ("member" in step)
        assert "update" not in added + dropped

    def test_the_last_entry_of_a_list_is_dropped_after_the_create_of_another(self, project: Path) -> None:
        elements = _field(_INTERFACE, "data_elements")
        message = self._refused(project, "remove", elements)
        assert "after the create of the one that replaces it" in message
        verb, path = _advised(message.replace("<identity>", '"value"'))
        remove = {"operation": verb, "address": {**elements, "path": path}}
        new = {"name": "speed", "implementation_type": "float32"}
        create = {"operation": "create", "address": _below(elements, {"member": "speed"}), "value": new}

        assert _change_set(project, [create, remove])["status"] == "staged"
        assert _change_set(project, [remove])["error"] == SCHEMA_VIOLATION

    @pytest.mark.parametrize("name", ["satisfies", "measures"])
    def test_a_remove_of_an_empty_collection_is_left_out(self, project: Path, name: str) -> None:
        message = self._refused(project, "remove", _field(_CONSUMER_PORT, name))

        assert message.startswith(f"leave this remove out: '{name}' holds nothing here; ")
        assert _change_set(project, [_OTHER])["status"] == "staged"

    @pytest.mark.parametrize(
        ("address", "value", "cleared"),
        [
            pytest.param(_field(_SWC, "description"), "Another text", '""', id="an-empty-default"),
            pytest.param(_field(_UNREFERENCED, "package"), "Diagnostics", "null", id="a-null-default"),
            pytest.param(
                _field({"layer": "hardware", "element": "RAM0"}, "enforcement"),
                "advisory",
                '"strict"',
                id="a-stated-default",
            ),
            pytest.param(_field({"layer": "tasks", "element": "Task_10ms"}, "priority"), 6, None, id="a-required-one"),
            pytest.param(
                _field({"layer": "connectors", "element": "Example_to_Consumer"}, "from", "port"),
                "pOut",
                None,
                id="a-required-one-of-an-object",
            ),
        ],
    )
    def test_a_plain_field_is_given_a_value_and_cleared_by_an_update(
        self, project: Path, address: dict[str, Any], value: Any, cleared: str | None
    ) -> None:
        name = address["path"][-1]["field"]
        given = self._refused(project, "create", address)
        assert given.startswith(f"to give '{name}' a value, update it at this address")
        assert _change_set(project, [{"operation": "update", "address": address, "value": value}])["status"] == "staged"

        engine_model.commit(project, {"operation": "update", "address": address, "value": value})
        taken = self._refused(project, "remove", address)
        if cleared is None:
            assert taken.startswith(f"to change '{name}', update it at this address: it is required, ")
            return
        assert taken.startswith(f"to clear '{name}', update it at this address to {cleared}")
        update = {"operation": "update", "address": address, "value": json.loads(cleared)}
        assert _change_set(project, [update])["status"] == "staged"

        engine_model.commit(project, update)
        again = self._refused(project, "remove", address)
        assert again.startswith(f"leave this remove out: '{name}' is {cleared} here already") and "update" not in again
        assert _change_set(project, [_OTHER])["status"] == "staged"

    def test_two_fields_that_change_together_are_sent_on_the_object_that_holds_both(self, project: Path) -> None:
        run = _below(_SWC, {"field": "runnables"}, {"member": "ExampleRun"})
        budget = {"wcet": "5us", "wcet_type": "gross"}
        message = self._refused(project, "create", _field(run, "wcet"))
        alone = {"operation": "update", "address": _field(run, "wcet"), "value": "5us"}
        assert _change_set(project, [alone])["error"] == SCHEMA_VIOLATION
        tied = "update it at this address, or, where another field has to change with it, "
        assert message.startswith(f"to give 'wcet' a value, {tied}")
        verb, path = _advised(message)
        assert path == run["path"]
        given = {"operation": verb, "address": run, "value": {**_held(project, run), **budget}}
        assert _change_set(project, [given])["status"] == "staged"

        message = self._refused(project, "remove", _field(run, "wcet"), given)

        assert message.startswith("to clear 'wcet', update it at this address to null, or, where another field ")
        verb, path = _advised(message)
        assert path == run["path"]
        cleared = {"operation": verb, "address": run, "value": _held(project, run)}
        assert _change_set(project, [given, cleared, _OTHER])["status"] == "staged"

    @pytest.mark.parametrize(
        ("given", "names", "value"),
        [
            ([_PLAIN_TYPE_CREATED], ("range", "min"), {"min": 0, "max": 3}),
            (
                [_UNIT_CREATED, _METHOD_CREATED],
                ("limits", "lower", "value"),
                {"lower": {"value": 0}, "upper": {"value": 9}},
            ),
        ],
        ids=["the-object", "an-object-in-it"],
    )
    def test_a_field_of_an_absent_object_is_reached_through_the_object(
        self, project: Path, given: list[dict[str, Any]], names: tuple[str, ...], value: dict[str, Any]
    ) -> None:
        address = _field(given[-1]["address"], *names)
        message = self._refused(project, "create", address, *given)
        assert message.startswith(f"to give '{names[-1]}' a value, update the field that holds it, ")
        verb, path = _advised(message)
        holder = {**given[-1]["address"], "path": path}
        assert holder == _field(given[-1]["address"], names[0])

        followed = _change_set(project, [*given, {"operation": verb, "address": holder, "value": value}])

        assert followed.get("status") == "staged", followed
        message = self._refused(project, "remove", address, *given)
        assert message.startswith(f"leave this remove out: '{names[-1]}' holds nothing here; ")

    def test_a_list_an_element_does_not_hold_takes_no_entry(self, project: Path) -> None:
        address = _field(_ENUM, "literals")
        entry = {
            "operation": "create",
            "address": _below(address, {"member": "Off"}),
            "value": {"name": "Off", "value": 0},
        }

        message = self._refused(project, "create", address, _ENUM_CREATED)

        assert message.startswith("'literals' holds no list here, so no entry can be created in it; ")
        assert _change_set(project, [_ENUM_CREATED, entry])["error"] == SCHEMA_VIOLATION
        assert self._refused(project, "remove", address, _ENUM_CREATED).startswith("leave this remove out: ")

    @pytest.mark.parametrize("verb", ["create", "remove"])
    def test_an_identity_field_is_changed_by_a_create_and_a_remove(self, project: Path, verb: str) -> None:
        member = _below(_SWC, {"field": "runnables"}, {"member": "ExampleRun"})
        for at, what in ((_UNREFERENCED, "element"), (member, "member")):
            message = self._refused(project, verb, _field(at, "name"))
            _opens_with_the_action(message, f"to change 'name', create a copy of this {what} ")

        assert _change_set(project, _rename(project))["status"] == "staged"

    @pytest.mark.parametrize("verb", ["create", "remove"])
    @pytest.mark.parametrize("name", ["period", "name", "disabled_modes"])
    def test_a_field_of_an_event_is_changed_by_replacing_the_event(self, project: Path, verb: str, name: str) -> None:
        message = self._refused(project, verb, _field(_EVENT, name))
        _opens_with_the_action(message, f"to change '{name}', create a changed copy")
        advised, path = _advised(message)
        remove = {"operation": advised, "address": {**_EVENT, "path": path}}
        create = {
            "operation": "create",
            "address": _below(_EVENTS, {"member": _TIMING_20MS}),
            "value": _TIMING_20MS,
        }

        assert _change_set(project, [create, remove])["status"] == "staged"

    @pytest.mark.parametrize("verb", ["create", "remove"])
    @pytest.mark.parametrize(("address", "name"), [(_SWC, "group"), (_INTERFACE, "kind")], ids=["group", "kind"])
    def test_a_field_no_change_set_changes_names_no_action(
        self, project: Path, verb: str, address: dict[str, Any], name: str
    ) -> None:
        assert self._refused(project, verb, _field(address, name)).startswith(f"'{name}' is declared immutable")

    @pytest.mark.parametrize("verb", ["create", "remove"])
    @pytest.mark.parametrize("holder", [_SWC, _EVENT], ids=["an-element", "an-event"])
    def test_a_uuid_is_left_alone_or_set_where_none_is_held(
        self, project: Path, verb: str, holder: dict[str, Any]
    ) -> None:
        address = _field(holder, "uuid")
        held = _held(project, address)
        assert self._refused(project, verb, address).startswith(f"leave this operation out to keep '{held}'")
        assert _change_set(project, [_OTHER])["status"] == "staged"
        path = project / "model" / "swc" / "example" / "ExampleSWC.yaml"
        text = path.read_text(encoding="utf-8")
        path.write_text(re.sub(r"\n *uuid: [^\n]*", "", text), encoding="utf-8", newline="\n")

        message = self._refused(project, verb, address)

        if verb == "remove":
            assert message.startswith("leave this remove out: 'uuid' holds nothing here; ")
            return
        assert message.startswith("to give this one a 'uuid', update it at this address to a value no other ")
        assert _change_set(project, [{"operation": "update", "address": address, "value": held}])["status"] == "staged"

    @pytest.mark.parametrize("verb", ["create", "remove"])
    @pytest.mark.parametrize(
        ("holder", "named"),
        [(_SWC, "'description'"), (_below(_SWC, {"field": "satisfies"}, {"member": "REQ_EXAMPLE_001@1"}), "nothing")],
        ids=["an-element", "a-plain-string"],
    )
    def test_an_undeclared_field_is_an_address_to_correct(
        self, project: Path, verb: str, holder: dict[str, Any], named: str
    ) -> None:
        message = self._refused(project, verb, _field(holder, "descripton"))

        assert message.startswith("correct the address: ")
        assert named in message


_LIMITS = {"lower": {"value": 0}, "upper": {"value": 9}}
#: The layer and the kind of an element, the fields of it stated beside its name, the field updated inside an object it
#: does not hold and a value for it; then how much of that path the outermost absent object takes, and a whole value.
_ABSENT_OBJECTS = [
    pytest.param("application_types", "application_type", {}, ("range", "min"), 0, 1, {"min": 0, "max": 3}, id="range"),
    pytest.param(
        "application_types", "application_type", {}, ("conversion", "factor"), 2.0, 1, {"factor": 2.0}, id="conversion"
    ),
    pytest.param(
        "application_types",
        "application_type",
        {},
        ("conversion", "limits"),
        _LIMITS,
        1,
        {"factor": 2.0, "limits": _LIMITS},
        id="limits-of-an-absent-conversion",
    ),
    pytest.param(
        "application_types",
        "application_type",
        {},
        ("conversion", "limits", "upper", "value"),
        8,
        1,
        {"factor": 2.0, "limits": _LIMITS},
        id="three-absent-objects",
    ),
    pytest.param(
        "application_types",
        "application_type",
        {"conversion": {"factor": 2.0}},
        ("conversion", "limits", "lower"),
        {"value": 1},
        2,
        _LIMITS,
        id="limits-of-a-held-conversion",
    ),
    pytest.param(
        "application_types",
        "application_type",
        {"conversion": {"factor": 2.0, "limits": {"upper": {"value": 9}}}},
        ("conversion", "limits", "lower", "value"),
        1,
        3,
        {"value": 0},
        id="one-limit-of-a-held-conversion",
    ),
    pytest.param("compu_methods", "linear", {}, ("limits", "upper"), {"value": 8}, 1, _LIMITS, id="limits"),
    pytest.param(
        "compu_methods",
        "linear",
        {"limits": {"upper": {"value": 9}}},
        ("limits", "lower", "value"),
        1,
        2,
        {"value": 0},
        id="one-limit",
    ),
]


def _optional_objects(kind: reg.ElementKindDescriptor) -> set[tuple[str, ...]]:
    """The path, as field names, of every optional object of *kind*, at any depth and inside list members too."""
    found: set[tuple[str, ...]] = set()
    for field in kind.fields:
        if field.element_kind is not None and not field.required:
            found.add((field.name,))
        nested = field.collection.member_kinds if field.collection is not None else (field.element_kind,)
        for name in filter(None, nested):
            found |= {(field.name, *path) for path in _optional_objects(reg.current().element_kind(name))}
    return found


class TestAnUpdateInsideAnObjectTheElementDoesNotHold:
    """It is refused with the one update that gives the object a value, and that update is staged.

    Not reached: a held field that excludes the object (a ``compu_method_ref`` beside a ``conversion``). The advised
    update is then refused by that rule, which names both fields.
    """

    @staticmethod
    def _commit(project: Path, layer: str, kind: str, held: dict[str, Any]) -> dict[str, Any]:
        """Commit an element ``Plain_T`` of *kind* that holds *held*, and return its address."""
        unit = {"unit" if kind == "linear" else "unit_ref": "Celsius"}
        address = {"layer": layer, "element": "Plain_T"}
        value = {"name": "Plain_T", "kind": kind, **unit, **held}
        engine_model.commit(project, _UNIT_CREATED, {"operation": "create", "address": address, "value": value})
        return address

    @staticmethod
    def _files(project: Path) -> dict[str, bytes]:
        root = project / "model"
        return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}

    @pytest.mark.parametrize(("layer", "kind", "held", "names", "value", "depth", "whole"), _ABSENT_OBJECTS)
    def test_the_advice_names_the_outermost_object_and_is_staged(
        self,
        project: Path,
        layer: str,
        kind: str,
        held: dict[str, Any],
        names: tuple[str, ...],
        value: Any,
        depth: int,
        whole: Any,
    ) -> None:
        element = self._commit(project, layer, kind, held)
        update = {"operation": "update", "address": _field(element, *names), "value": value}

        refused = _change_set(project, [update])

        assert (refused["error"], refused["addresses"]) == (SCHEMA_VIOLATION, [update["address"]])
        assert refused["message"].startswith(f"to give '{names[-1]}' a value, update the field that holds it, ")
        verb, path = _advised(refused["message"])
        assert (verb, path) == ("update", _field(element, *names[:depth])["path"])
        advised = {"operation": verb, "address": {**element, "path": path}, "value": whole}
        assert _change_set(project, [advised])["status"] == "staged"
        assert _change_set(project, [advised, update])["status"] == "staged", "the object holds a value by then"

    @pytest.mark.parametrize("names", [("range", "min"), ("conversion", "limits")], ids=["a-field", "an-object"])
    def test_a_clear_there_is_left_out(self, project: Path, names: tuple[str, ...]) -> None:
        element = self._commit(project, "application_types", "application_type", {})
        clear = {"operation": "update", "address": _field(element, *names), "value": None}

        refused = _change_set(project, [clear, _OTHER])

        assert (refused["error"], refused["addresses"]) == (SCHEMA_VIOLATION, [clear["address"]])
        assert refused["message"] == f"leave this update out: '{names[-1]}' holds nothing here"
        assert _change_set(project, [_OTHER])["status"] == "staged"

    def test_an_undeclared_name_is_named_before_the_missing_object(self, project: Path) -> None:
        """In the address only: what the value holds is not read while the object is missing."""
        element = self._commit(project, "application_types", "application_type", {})
        in_the_value = _field(element, "conversion", "limits")
        in_the_address = _field(element, "conversion", "limit")

        answers = [
            _change_set(project, [{"operation": "update", "address": address, "value": {"lowest": 0}}])
            for address in (in_the_value, in_the_address)
        ]

        assert [answer["error"] for answer in answers] == [SCHEMA_VIOLATION, UNKNOWN_FIELD]
        assert answers[0]["message"].startswith("to give 'limits' a value, update the field that holds it, ")

    def test_it_is_recorded_and_changes_nothing(self, project: Path) -> None:
        element = self._commit(project, "application_types", "application_type", {})
        before, token = self._files(project), fixtures.current_baseline_token(project)
        address = _field(element, "range", "min")

        _change_set(project, [{"operation": "update", "address": address, "value": 0}])

        lines = (project / "dist" / AUDIT_FILENAME).read_text(encoding="utf-8").splitlines()
        (record,) = [json.loads(line) for line in lines]
        assert record["operation"] == CHANGE_SET_REJECTED
        assert (record["args"]["error"], record["args"]["addresses"]) == (SCHEMA_VIOLATION, [address])
        assert self._files(project) == before
        assert fixtures.current_baseline_token(project) == token

    def test_every_optional_object_of_the_model_has_a_case(self) -> None:
        """Derived from the registry, objects inside list members included; a required object is always held."""
        declared = {
            (layer.name, kind.kind, path)
            for layer in reg.current().layers
            for kind in layer.top_level_kinds
            for path in _optional_objects(kind)
        }
        covered: set[tuple[str, str, tuple[str, ...]]] = set()
        for layer, kind, _held_fields, names, *_ in (case.values for case in _ABSENT_OBJECTS):
            covered |= {(layer, kind, names[:end]) for end in range(1, len(names) + 1)}
        assert declared <= covered, declared - covered


_CONSUMER = {"layer": "swc", "element": "ExampleConsumerSWC"}
_CONSUMER_EVENTS = _below(_CONSUMER, {"field": "runnables"}, {"member": "ExampleConsumerRun"}, {"field": "events"})
_OFF, _SLEEP = (
    {"port": "rMode", "mode_group_ref": "/Modes/Group", "mode_ref": f"/Modes/{mode}"} for mode in ("Off", "Sleep")
)


def _event(event: dict[str, Any], *modes: dict[str, Any]) -> dict[str, Any]:
    """*event* off in *modes*: its value and, since a list left empty is no part of it, its identity too."""
    return {**event, "disabled_modes": list(modes)} if modes else event


def _event_created(event: dict[str, Any]) -> dict[str, Any]:
    return {"operation": "create", "address": _below(_CONSUMER_EVENTS, {"member": event}), "value": event}


class TestAMemberInsideAnEventIsChangedWithTheEvent:
    """A ``create`` or a ``remove`` of one disabled mode is refused as an ``update`` there is, and the advice is staged.

    Not reached: a map inside such a member, which no kind declares. An event itself is created and removed as any
    member is.
    """

    _EVENTS_WITH_MODES = [
        pytest.param({"type": "timing", "period": 0.05}, id="timing"),
        pytest.param({"type": "data", "port": "rIn", "element": "value"}, id="data"),
    ]

    @staticmethod
    def _commit(project: Path, *events: dict[str, Any]) -> None:
        """Commit *events* on the consumer, with the port their modes are received over."""
        interface = {
            "name": "IMode",
            "kind": "external_interface",
            "external_ref": "/Modes",
            "external_dest": "MODE-SWITCH-INTERFACE",
        }
        port = {"name": "rMode", "direction": "require", "interface": "IMode"}
        engine_model.commit(
            project,
            _create("interfaces", interface),
            {
                "operation": "create",
                "address": _below(_CONSUMER, {"field": "ports"}, {"member": "rMode"}),
                "value": port,
            },
            *(_event_created(event) for event in events),
        )

    @staticmethod
    def _inside(event: dict[str, Any], mode: dict[str, Any], verb: str) -> dict[str, Any]:
        address = _below(_CONSUMER_EVENTS, {"member": event}, {"field": "disabled_modes"}, {"member": mode})
        return {"operation": verb, "address": address, **({"value": mode} if verb == "create" else {})}

    @pytest.mark.parametrize("event", _EVENTS_WITH_MODES)
    @pytest.mark.parametrize(
        ("verb", "before", "after"),
        [
            pytest.param("create", (), (_OFF,), id="the-first"),
            pytest.param("create", (_OFF,), (_OFF, _SLEEP), id="another"),
            pytest.param("remove", (_OFF, _SLEEP), (_OFF,), id="one-of-two"),
            pytest.param("remove", (_OFF,), (), id="the-last"),
        ],
    )
    def test_the_advised_exchange_is_staged(
        self,
        project: Path,
        event: dict[str, Any],
        verb: str,
        before: tuple[dict[str, Any], ...],
        after: tuple[dict[str, Any], ...],
    ) -> None:
        held, wanted = _event(event, *before), _event(event, *after)
        self._commit(project, held)
        (mode,) = [mode for mode in (*before, *after) if (mode in before) != (mode in after)]
        operation = self._inside(held, mode, verb)

        refused = _change_set(project, [operation])

        assert (refused["error"], refused["addresses"]) == (IMMUTABLE_FIELD, [operation["address"]])
        member = _below(_CONSUMER_EVENTS, {"member": held})
        goal = {"create": "add", "remove": "drop"}[verb]
        assert _advised(refused["message"]) == ("remove", member["path"])
        assert refused["message"].startswith(
            f"to {goal} this member, create a changed copy of the member around it and remove that member, [{{"
        )
        assert "its own identity" in refused["message"]
        advised = [_event_created(wanted), {"operation": "remove", "address": member}]
        engine_model.commit(project, *advised)
        names = [
            tuple(entry["disabled_modes"])
            for entry in _held(project, _CONSUMER_EVENTS)
            if event.items() <= entry.items()
        ]
        assert names == [after]

    def test_every_collection_inside_such_a_member_has_a_case(self) -> None:
        kinds = reg.current().kinds
        inside = {
            (kind, below.name, below.collection.kind)
            for holder in kinds.values()
            for field in holder.fields
            if field.collection is not None and field.collection.member_identity == "whole_value"
            for kind in field.collection.member_kinds
            for below in kinds[kind].fields
            if below.collection is not None
        }
        assert inside == {("timing_event", "disabled_modes", "list"), ("data_event", "disabled_modes", "list")}

    @pytest.mark.parametrize("verb", ["create", "remove"])
    def test_an_event_the_element_does_not_hold_is_the_missing_target(self, project: Path, verb: str) -> None:
        self._commit(project)
        absent = {"type": "timing", "period": 0.05}

        operation = self._inside(absent, _OFF, verb)

        refused = _change_set(project, [operation])

        assert (refused["error"], refused["addresses"]) == ("broken-reference", [operation["address"]])
        assert "names a collection member that is not there" in refused["message"]

    @pytest.mark.parametrize("verb", ["create", "remove"])
    def test_a_field_of_the_mode_names_the_event_too(self, project: Path, verb: str) -> None:
        held = _event({"type": "timing", "period": 0.05}, _OFF)
        self._commit(project, held)
        address = _field(self._inside(held, _OFF, verb)["address"], "mode_ref")
        value = {"value": "/Modes/Sleep"} if verb == "create" else {}

        refused = _change_set(project, [{"operation": verb, "address": address, **value}])

        assert (refused["error"], refused["addresses"]) == (SCHEMA_VIOLATION, [address])
        assert refused["message"].startswith("to change 'mode_ref', create a changed copy of the member around it ")
        assert _advised(refused["message"]) == ("remove", _below(_CONSUMER_EVENTS, {"member": held})["path"])


_MODE = {"layer": "application_types", "element": "Mode"}
#: The two forms an enumeration states exactly one of, each with a value the agent task bench accepts.
_FORMS = {
    "compu_method_ref": "VehicleOperatingState_Values",
    "literals": [{"name": "IDLE", "value": 0}, {"name": "ACTIVE", "value": 1}],
}


def _create(layer: str, value: dict[str, Any]) -> dict[str, Any]:
    return {"operation": "create", "address": {"layer": layer, "element": value["name"]}, "value": value}


def _enum(name: str, form: str) -> dict[str, Any]:
    return _create("application_types", {"name": name, "kind": "enum", form: _FORMS[form]})


def _pair(name: str, verb: str) -> dict[str, Any]:
    """The operation *verb* on the entry that maps the enumeration *name*."""
    entry = _below({"layer": "mapping_sets", "element": "BrakeThermalMappings"}, {"field": "maps"}, {"member": name})
    value = {"value": {"application": name, "implementation": "uint8"}} if verb == "create" else {}
    return {"operation": verb, "address": entry, **value}


#: One element for each way a model refers to an application type, all of them naming ``Mode``; the mapping entry apart.
_REFERRERS = [
    _create(
        "application_types", {"name": "ModeRecord", "kind": "record", "fields": [{"name": "mode", "type": "Mode"}]}
    ),
    _create("application_types", {"name": "ModeArray", "kind": "array", "element_type": "Mode", "length": 2}),
    _create(
        "interfaces",
        {
            "name": "IMode",
            "kind": "sender_receiver",
            "data_elements": [{"name": "mode", "application_type": "Mode"}],
        },
    ),
    _create(
        "interfaces",
        {
            "name": "IModeService",
            "kind": "client_server",
            "operations": [
                {"name": "Set", "arguments": [{"name": "mode", "direction": "in", "application_type": "Mode"}]}
            ],
        },
    ),
    _create(
        "swc",
        {
            "name": "ModeKeeper",
            "group": "application",
            "memory": {"RAM": 1},
            "handle_termination_and_restart": "no_support",
            "data_type_mappings": ["BrakeThermalMappings"],
            "variables": [{"name": "mode", "access": "explicit", "application_type": "Mode"}],
        },
    ),
]


#: The operations that would move an enum to its other form: the form it has, the wanted one, the verb and its field.
_EXCHANGES = [
    pytest.param("compu_method_ref", "literals", "remove", "compu_method_ref", id="clear-the-reference"),
    pytest.param("compu_method_ref", "literals", "update", "literals", id="give-the-list"),
    pytest.param("literals", "compu_method_ref", "create", "compu_method_ref", id="give-the-reference"),
]


class TestAnEnumIsExchangedForOneInItsOtherForm:
    """An operation that would move an enum to its other form is told of the rename, and the rename is staged."""

    @pytest.fixture
    def bench(self, tmp_path: Path) -> Path:
        return copy_agent_task_bench(tmp_path)

    @pytest.mark.parametrize(("old", "new", "verb", "field"), _EXCHANGES)
    @pytest.mark.parametrize("referred_to", [False, True], ids=["unreferenced", "referenced"])
    def test_the_advised_rename_is_staged(
        self, bench: Path, old: str, new: str, verb: str, field: str, referred_to: bool
    ) -> None:
        engine_model.commit(bench, _enum("Mode", old), *([*_REFERRERS, _pair("Mode", "create")] if referred_to else []))
        stated = {} if verb == "remove" else {"value": _FORMS[field]}

        refused = _change_set(bench, [{"operation": verb, "address": _field(_MODE, field), **stated}])

        assert (refused["error"], refused["addresses"]) == (SCHEMA_VIOLATION, [_field(_MODE, field)])
        message = refused["message"]
        assert message.startswith(f"to state '{new}' instead of '{old}', create a copy of this element ")
        assert message.index("another name") < message.index("remove this one") < message.index("repoints every ref")
        assert ("never a field" in message) == (verb != "update")

        renamed = [_enum("Mode2", new), {"operation": "remove", "address": _MODE}]
        if referred_to:
            forgotten = _change_set(bench, renamed)
            assert forgotten["error"] == "broken-reference"
            roles = [
                (kind.kind, field.name)
                for kind in reg.current().kinds.values()
                for field in kind.fields
                if field.reference is not None and field.reference.layer == "application_types"
            ]
            assert len(forgotten["addresses"]) == len(roles), "every way to refer to the enum has a referrer here"
            repointed = [
                {"operation": "update", "address": address, "value": "Mode2"}
                for address in forgotten["addresses"]
                if address["layer"] != "mapping_sets"
            ]
            renamed[1:1] = [*repointed, _pair("Mode2", "create"), _pair("Mode", "remove")]
        assert _change_set(bench, renamed)["status"] == "staged"

    @pytest.mark.parametrize(
        ("element", "verb", "name", "advice"),
        [
            (
                {"kind": "enum", "compu_method_ref": "Any"},
                "create",
                "compu_method_ref",
                "to give '{}' a value, update it",
            ),
            ({"kind": "enum", "compu_method_ref": "Any"}, "create", "package", "to give '{}' a value, update it"),
            (
                {"kind": "enum", "compu_method_ref": "Any", "package": "P"},
                "remove",
                "package",
                "to clear '{}', update it",
            ),
            ({"kind": "enum", "literals": _FORMS["literals"]}, "create", "package", "to give '{}' a value, update it"),
            (
                {"kind": "enum", "literals": _FORMS["literals"]},
                "remove",
                "compu_method_ref",
                "leave this remove out: '{}' is null here already",
            ),
            (
                {"kind": "application_type", "conversion": {"factor": 2.0}},
                "create",
                "compu_method_ref",
                "to give '{}' a value, update it",
            ),
        ],
        ids=[
            "a-held-reference",
            "a-free-field",
            "a-held-free-field",
            "beside-a-list",
            "nothing-to-clear",
            "two-plain-fields",
        ],
    )
    def test_another_field_keeps_its_advice(
        self, project: Path, element: dict[str, Any], verb: str, name: str, advice: str
    ) -> None:
        """Two plain fields that exclude each other, the last case: an update clears one, the next gives the other."""
        stated = {"value": "Other"} if verb == "create" else {}
        created = _create("application_types", {"name": "Mode", **element})

        refused = _change_set(project, [created, {"operation": verb, "address": _field(_MODE, name), **stated}])

        assert (refused["error"], refused["addresses"]) == (SCHEMA_VIOLATION, [_field(_MODE, name)])
        assert refused["message"].startswith(advice.format(name))
        assert "instead of" not in refused["message"] and "another name" not in refused["message"]

    @pytest.mark.parametrize(("old", "new", "verb", "field"), _EXCHANGES)
    def test_an_enum_of_this_change_set_takes_the_form_in_its_create(
        self, bench: Path, old: str, new: str, verb: str, field: str
    ) -> None:
        """The rename is no way on here: the change set that created the element may not remove it."""
        stated = {} if verb == "remove" else {"value": _FORMS[field]}
        operation = {"operation": verb, "address": _field(_MODE, field), **stated}

        refused = _change_set(bench, [_enum("Mode", old), operation])

        assert (refused["error"], refused["addresses"]) == (SCHEMA_VIOLATION, [operation["address"]])
        assert refused["message"].startswith(
            f"to state '{new}' instead of '{old}', do so in the create of this element, which is in this change set"
        )
        assert refused["message"].index(REST_OF_THE_CREATE) < refused["message"].index("leave this operation out")
        renamed = [_enum("Mode", old), _enum("Mode2", new), {"operation": "remove", "address": _MODE}]
        assert _change_set(bench, renamed)["error"] == IDENTITY_CONFLICT
        assert _change_set(bench, [_enum("Mode", new)])["status"] == "staged"

    def test_a_misspelled_key_of_an_entry_is_named_first(self, project: Path) -> None:
        update = {"operation": "update", "address": _field(_ENUM, "literals"), "value": [{"name": "IDLE", "valu": 0}]}
        assert _change_set(project, [_ENUM_CREATED, update])["error"] == UNKNOWN_FIELD


_NEW_PORT = _below(_SWC, {"field": "ports"}, {"member": "pNew"})
_NEW_PORT_CREATED = {
    "operation": "create",
    "address": _NEW_PORT,
    "value": {"name": "pNew", "direction": "provide", "interface": "IExample"},
}
_AREA_ENTRIES = _below(_CONSUMER, {"field": "runnables"}, {"member": "ExampleConsumerRun"}, {"field": "can_enter"})
_ENTRY = _below(_AREA_ENTRIES, {"member": "EA"})
_AREAS_CREATED = [
    {
        "operation": "create",
        "address": _below(_CONSUMER, {"field": "exclusive_areas"}, {"member": name}),
        "value": {"name": name},
    }
    for name in ("EA", "EB")
]
_ENTRY_CREATED = {"operation": "create", "address": _ENTRY, "value": {"area": "EA"}}


def _respelled(operations: list[dict[str, Any]], old: str, new: str) -> list[dict[str, Any]]:
    """*operations* with *old* stated as *new* in every address, value and reference."""
    return json.loads(json.dumps(operations).replace(json.dumps(old), json.dumps(new)))


class TestWhatTheChangeSetCreatedTakesItsNewIdentityInItsCreate:
    """A create and a remove change an identity the model holds; what this change set created is not removed in it."""

    _ADVICE = "which is in this change set, at its address, in its value and in every reference to it, "

    @staticmethod
    def _the_pair_is_refused(project: Path, creates: list[dict[str, Any]], old: dict[str, Any]) -> None:
        """A create of the new one and a remove of *old* are no way on, since one of *creates* created it here."""
        refused = _change_set(project, [*creates, {"operation": "remove", "address": old}])
        assert (refused["error"], refused["addresses"]) == (IDENTITY_CONFLICT, [old])

    @pytest.mark.parametrize(
        ("created", "holder", "field", "value", "old", "new", "opening"),
        [
            pytest.param(
                [_UNIT_CREATED, _METHOD_CREATED],
                _UNIT_CREATED["address"],
                "name",
                "Kelvin",
                "Celsius",
                "Kelvin",
                "to change 'name', state the new 'name' in the create of this element, ",
                id="an-element",
            ),
            pytest.param(
                [_NEW_PORT_CREATED],
                _NEW_PORT,
                "name",
                "pOther",
                "pNew",
                "pOther",
                "to change 'name', state the new 'name' in the create of this member, ",
                id="a-member",
            ),
        ],
    )
    def test_the_advised_create_is_staged(
        self,
        project: Path,
        created: list[dict[str, Any]],
        holder: dict[str, Any],
        field: str,
        value: Any,
        old: str,
        new: str,
        opening: str,
    ) -> None:
        address = _field(holder, field)

        refused = _change_set(project, [*created, {"operation": "update", "address": address, "value": value}])

        assert (refused["error"], refused["addresses"]) == (IMMUTABLE_FIELD, [address])
        assert refused["message"].startswith(opening + self._ADVICE)
        assert "leave this operation out" in refused["message"]
        assert "remove this one" not in refused["message"]
        respelled = _respelled(created, old, new)
        assert _change_set(project, respelled)["status"] == "staged"
        self._the_pair_is_refused(project, [*created, respelled[0]], holder)

    def test_an_entry_that_is_all_identity_is_told_how_it_is_kept(self, project: Path) -> None:
        created = [*_AREAS_CREATED, _ENTRY_CREATED]

        refused = _change_set(project, [*created, {"operation": "update", "address": _ENTRY, "value": {}}])

        assert (refused["error"], refused["addresses"]) == (IMMUTABLE_FIELD, [_ENTRY])
        assert refused["message"].startswith("to keep this member, send it whole, its identity included (area)")
        assert "create" not in refused["message"] and "exchange" not in refused["message"]
        kept = {"operation": "update", "address": _ENTRY, "value": {"area": "EA"}}
        assert _change_set(project, [*created, kept])["status"] == "staged"
        (other,) = _respelled([_ENTRY_CREATED], "EA", "EB")
        self._the_pair_is_refused(project, [*created, other], _ENTRY)

    @pytest.mark.parametrize("verb", ["create", "remove"])
    def test_the_other_verbs_at_that_field_say_the_same(self, project: Path, verb: str) -> None:
        address = _field(_NEW_PORT, "name")
        operation = {"operation": verb, "address": address, **({"value": "pOther"} if verb == "create" else {})}

        refused = _change_set(project, [_NEW_PORT_CREATED, operation])

        assert (refused["error"], refused["addresses"]) == (SCHEMA_VIOLATION, [address])
        assert refused["message"].startswith("to change 'name', state the new 'name' in the create of this member, ")

    def test_a_member_inside_a_created_element_is_still_exchanged(self, project: Path) -> None:
        """It came with the element's create, not with one of its own, so a create and a remove reach it."""
        element = {"layer": "interfaces", "element": "INew"}
        member = {"name": "speed", "implementation_type": "float32"}
        created = _create("interfaces", {"name": "INew", "kind": "sender_receiver", "data_elements": [member]})
        old, new = (_below(element, {"field": "data_elements"}, {"member": name}) for name in ("speed", "pace"))

        refused = _change_set(project, [created, {"operation": "update", "address": _field(old, "name"), "value": "x"}])

        assert refused["message"].startswith("to change 'name', create a copy of this member at the new identity, ")
        advised = [
            {"operation": "create", "address": new, "value": {**member, "name": "pace"}},
            {"operation": "remove", "address": old},
        ]
        assert _change_set(project, [created, *advised])["status"] == "staged"


def _created(address: dict[str, Any], value: Any) -> dict[str, Any]:
    return {"operation": "create", "address": address, "value": value}


def _removed(address: dict[str, Any]) -> dict[str, Any]:
    return {"operation": "remove", "address": address}


def _memory_created(name: str) -> list[dict[str, Any]]:
    """A memory element *name* and its budget in both components, since each budgets every memory element."""
    pool = {"name": name, "kind": "memory", "type": "RAM", "size": 4096, "threshold": 0.8, "accessible": ["CORE0"]}
    keys = (_below(component, {"field": "memory"}, {"key": name}) for component in (_SWC, _CONSUMER))
    return [_create("hardware", pool), *(_created(address, 16) for address in keys)]


def _elements_created(*names: str) -> list[dict[str, Any]]:
    """The data elements *names* of :data:`_INTERFACE`, each in a create of its own."""
    return [_created(_below(_ELEMENTS, {"member": name}), _element(name)) for name in names]


def _element(name: str) -> dict[str, Any]:
    return {"name": name, "implementation_type": "float32"}


_PORTS = _field(_SWC, "ports")
_MEMORY = _field(_SWC, "memory")
_ELEMENTS = _field(_INTERFACE, "data_elements")
_CONSUMER_RUN = _below(_CONSUMER, {"field": "runnables"}, {"member": "ExampleConsumerRun"})


def _delta(project: Path, *operations: dict[str, Any]) -> list[tuple[str, str]]:
    """What the staged change set *operations* changes: each delta entry's operation and address, sorted."""
    answer = _change_set(project, list(operations))
    assert answer.get("status") == "staged", answer
    return _changes(answer["delta"])


def _changes(entries: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return sorted((entry["operation"], json.dumps(entry["address"], sort_keys=True)) for entry in entries)


def _updated(address: dict[str, Any], value: Any) -> dict[str, Any]:
    return {"operation": "update", "address": address, "value": value}


def _port_created(name: str) -> list[dict[str, Any]]:
    value = {"name": name, "direction": "provide", "interface": "IExample", "description": "Kept."}
    return [_created(_below(_PORTS, {"member": name}), value)]


class _Entries(NamedTuple):
    """A collection, the operations that create an entry of it by name, and a change of the one it holds."""

    address: dict[str, Any]
    create: Callable[[str], list[dict[str, Any]]]
    names: tuple[str, str]
    changed: dict[str, Any]

    def step(self, name: str) -> dict[str, Any]:
        return {"key" if self.address == _MEMORY else "member": name}

    def stated(self, project: Path, *creates: dict[str, Any]) -> dict[str, Any]:
        """The client's update: the collection as first read, the one held entry changed, and the entry of *creates*."""
        entry, field = self.changed["address"]["path"][1], self.changed["address"]["path"][2:]
        own = [
            item
            for item in creates
            if item["address"] == _below(self.address, *item["address"].get("path", [])[-1:]) != self.address
        ]
        if self.address == _MEMORY:
            added = {item["address"]["path"][-1]["key"]: item["value"] for item in own}
            return _updated(self.address, {entry["key"]: self.changed["value"], **added})
        (held,) = (each for each in _held(project, self.address) if each["name"] == entry["member"])
        changed = {**held, field[0]["field"]: self.changed["value"]}
        return _updated(self.address, [changed, *(item["value"] for item in own)])


_COLLECTIONS = [
    pytest.param(
        _Entries(
            _PORTS,
            _port_created,
            ("pNew", "pOther"),
            _updated(_below(_PORTS, {"member": "pOut"}, {"field": "description"}), "Changed."),
        ),
        id="a-list",
    ),
    pytest.param(
        _Entries(_MEMORY, _memory_created, ("RAM1", "RAM2"), _updated(_below(_MEMORY, {"key": "RAM0"}), 1)),
        id="a-map",
    ),
]


@pytest.mark.parametrize("entries", _COLLECTIONS)
class TestACollectionUpdateNamesEachWayOn:
    """An ``update`` of a whole collection that also adds an entry or leaves one out, in the client's own value.

    The entry left out may be forgotten or meant to go, and one stated after its remove may come from a list read
    before it. The text names both ways. Each is followed with the same update, whose own change stays in the delta
    and beside which nothing else changes.
    """

    @staticmethod
    def _refused(project: Path, entries: _Entries, operations: list[dict[str, Any]], code: str) -> str:
        refused = _change_set(project, operations)
        assert (refused["error"], refused["addresses"]) == (code, [entries.address])
        return refused["message"]

    @staticmethod
    def _in_order(message: str, *parts: str) -> None:
        places = [message.index(part) for part in parts]
        assert places == sorted(places) and places[0] == 0, message

    def test_an_entry_the_model_holds_is_left_out(self, project: Path, entries: _Entries) -> None:
        creates = entries.create(entries.names[0])
        update = entries.stated(project)
        engine_model.commit(project, *creates)

        message = self._refused(project, entries, [update], SCHEMA_VIOLATION)

        step = json.dumps(entries.step(entries.names[0]))
        self._in_order(message, f"to keep {step}, state it in this update", "to drop it, remove it at its own address")
        assert _delta(project, entries.stated(project, *creates)) == _changes([entries.changed])
        removes = [_removed(item["address"]) for item in reversed(creates)]
        assert _delta(project, *removes, update) == _changes([*removes, entries.changed])

    def test_an_entry_the_change_set_created_is_left_out(self, project: Path, entries: _Entries) -> None:
        creates = entries.create(entries.names[0])
        update = entries.stated(project)

        message = self._refused(project, entries, [*creates, update], SCHEMA_VIOLATION)

        step = entries.step(entries.names[0])
        self._in_order(
            message, f"to keep {json.dumps(step)}, state it in this update", "to drop it, leave out its create"
        )
        assert "remove" not in message
        kept = [*creates, entries.stated(project, *creates)]
        assert _delta(project, *kept) == _changes([*creates, entries.changed])
        assert _delta(project, update) == _changes([entries.changed])
        refused = _change_set(project, [*creates, _removed(_below(entries.address, step))])
        assert refused["error"] == IDENTITY_CONFLICT

    def test_an_entry_the_change_set_removed_is_stated_again(self, project: Path, entries: _Entries) -> None:
        creates = entries.create(entries.names[0])
        short = entries.stated(project)
        stale = entries.stated(project, *creates)
        engine_model.commit(project, *creates)
        removes = [_removed(item["address"]) for item in reversed(creates)]

        message = self._refused(project, entries, [*removes, stale], SCHEMA_VIOLATION)

        step = json.dumps(entries.step(entries.names[0]))
        self._in_order(message, f"to remove {step}, leave it out of this update", "to keep it, leave out its remove")
        assert "create" not in message
        assert _delta(project, *removes, short) == _changes([*removes, entries.changed])
        assert _delta(project, stale) == _changes([entries.changed])

    def test_a_new_entry_is_created_before_the_update(self, project: Path, entries: _Entries) -> None:
        creates = entries.create(entries.names[0])
        own = _below(entries.address, entries.step(entries.names[0]))
        given = [item for item in creates if item["address"] != own]
        update = entries.stated(project, *creates)

        message = self._refused(project, entries, [*given, update], SCHEMA_VIOLATION)

        self._in_order(message, f"to add {json.dumps(entries.step(entries.names[0]))}, create it at its own address")
        assert "to keep" not in message and "to drop" not in message
        assert _delta(project, *creates, update) == _changes([*creates, entries.changed])

    @pytest.mark.parametrize("created_here", [False, True], ids=["held", "created-here"])
    def test_one_entry_stands_in_place_of_another(self, project: Path, entries: _Entries, created_here: bool) -> None:
        old, new = (entries.create(name) for name in entries.names)
        own = _below(entries.address, entries.step(entries.names[1]))
        update = entries.stated(project, *new)
        here = old if created_here else []
        if not created_here:
            engine_model.commit(project, *old)
        given = [*here, *(item for item in new if item["address"] != own)]

        message = self._refused(project, entries, [*given, update], IMMUTABLE_FIELD)

        left, added = (json.dumps(entries.step(name)) for name in entries.names)
        self._in_order(message, f"to add {added}, create it", f"to keep {left}, state it", "to drop it, ")
        both = entries.stated(project, *new, *old)
        assert _delta(project, *here, *new, both) == _changes([*here, *new, entries.changed])
        gone = [] if created_here else [_removed(item["address"]) for item in reversed(old)]
        assert _delta(project, *new, *gone, update) == _changes([*new, *gone, entries.changed])


class TestWhatACollectionUpdateSaysOfItsEntries:
    """The entries one by one, where they are not all of one sort, carry no name or are stated twice."""

    @staticmethod
    def _refused(project: Path, given: list[dict[str, Any]], address: dict[str, Any], value: Any, code: str) -> str:
        refused = _change_set(project, [*given, _updated(address, value)])
        assert (refused["error"], refused["addresses"]) == (code, [address])
        return refused["message"]

    def test_a_created_and_a_held_entry_go_each_its_own_way(self, project: Path) -> None:
        pace, speed = _elements_created("pace", "speed")
        value = _below(_ELEMENTS, {"member": "value"})

        message = self._refused(project, [pace, speed], _ELEMENTS, [_element("pace")], SCHEMA_VIOLATION)

        assert re.findall(r'to keep (\{"member": "\w+"\}), state it', message) == [
            '{"member": "value"}',
            '{"member": "speed"}',
        ]
        assert message.index("remove it at its own address") < message.index("leave out its create")
        assert _delta(project, pace, _removed(value)) == _changes([pace, _removed(value)])

    def test_many_entries_left_out_are_counted(self, project: Path) -> None:
        names = [f"pMore{number}" for number in range(5)]
        ports = [_port_created(name)[0] for name in names]
        engine_model.commit(project, *ports)

        message = self._refused(project, [], _PORTS, [_held(project, _PORTS)[0]], SCHEMA_VIOLATION)

        assert [name in message for name in names] == [True, True, True, False, False]
        assert "and 2 more, state them in this update" in message

    @pytest.mark.parametrize(
        ("address", "value"),
        [
            pytest.param(_AREA_ENTRIES, [{}], id="without-its-identity"),
            pytest.param(_AREA_ENTRIES, [{"area": "EB"}], id="another-one"),
            pytest.param(_CONSUMER_RUN, {"can_enter": [{"area": "EB"}]}, id="in-a-replaced-runnable"),
        ],
    )
    def test_an_entry_that_is_all_identity(self, project: Path, address: dict[str, Any], value: Any) -> None:
        if address == _CONSUMER_RUN:
            value = {**_held(project, address), **value}
        created = [*_AREAS_CREATED, _ENTRY_CREATED]

        refused = _change_set(project, [*created, _updated(address, value)])

        assert (refused["error"], refused["addresses"]) == (IMMUTABLE_FIELD, [_AREA_ENTRIES])
        message = refused["message"]
        assert message.startswith("state each member with its identity (area)" if value == [{}] else "to add ")
        assert message.index('to keep {"member": "EA"}') < message.index("leave out its create")
        assert "null" not in message
        assert _change_set(project, [*created, _updated(_AREA_ENTRIES, [{"area": "EA"}])])["status"] == "staged"
        other = _respelled([_ENTRY_CREATED], "EA", "EB")
        assert _delta(project, *_AREAS_CREATED, *other) == _changes([*_AREAS_CREATED, *other])

    def test_a_member_inside_a_created_element_is_removed_like_a_held_one(self, project: Path) -> None:
        interface = {"name": "INew", "kind": "sender_receiver", "data_elements": [_element("pace"), _element("speed")]}
        element = _create("interfaces", interface)
        elements = _field({"layer": "interfaces", "element": "INew"}, "data_elements")

        message = self._refused(project, [element], elements, [_element("pace")], SCHEMA_VIOLATION)

        assert "remove it at its own address" in message and "leave out" not in message
        assert _delta(project, element, _removed(_below(elements, {"member": "speed"}))) == _changes([element])

    @pytest.mark.parametrize(
        ("address", "entry"),
        [
            pytest.param(_EVENTS, {"type": "timing", "period": 0.01}, id="an-event"),
            pytest.param(_field(_SWC, "satisfies"), "REQ_EXAMPLE_001@1", id="a-link"),
        ],
    )
    def test_an_entry_that_is_its_own_identity_is_stated_again_after_its_remove(
        self, project: Path, address: dict[str, Any], entry: Any
    ) -> None:
        """A create of it would be accepted there, and would cancel the remove."""
        held, remove = _held(project, address), _removed(_below(address, {"member": entry}))

        message = self._refused(project, [remove], address, held, SCHEMA_VIOLATION)

        assert message.startswith("to remove ") and "create" not in message
        assert message.index("leave it out of this update") < message.index("leave out its remove")
        assert _delta(project, remove, _updated(address, [])) == _changes([remove])

    @pytest.mark.parametrize("created", [0, 1, 2])
    def test_equal_events_are_dropped_one_by_one(self, project: Path, created: int) -> None:
        """Each remove takes one of them, and one a create of this change set added goes with that create."""
        event = {"type": "timing", "period": 0.01}
        create = _created(_below(_EVENTS, {"member": event}), event)
        if created < 2:
            engine_model.commit(project, *[create] * (2 - created))
        assert len(_held(project, _EVENTS)) == 3 - created

        message = self._refused(project, [create] * created, _EVENTS, [], SCHEMA_VIOLATION)

        held, _, made = message.partition("leave out its create" if created == 1 else "leave out their create")
        assert ("remove each at its own address" in held) == (created < 2)
        assert bool(made) == (created > 0)
        assert re.findall(r"\((\d) of them\)", message) == [str(count) for count in (3 - created, created) if count > 1]
        removes = [_removed(create["address"])] * (3 - created)
        assert _change_set(project, [*removes, _updated(_EVENTS, [])])["status"] == "staged"

    def test_a_created_event_is_left_out_of_the_list(self, project: Path) -> None:
        event = _below(_EVENTS, {"member": _TIMING_20MS})

        message = self._refused(
            project, [_created(event, _TIMING_20MS)], _EVENTS, _held(project, _EVENTS), SCHEMA_VIOLATION
        )

        assert message.index("to keep ") == 0 < message.index("to drop it, leave out its create")

    def test_a_member_stated_twice_in_place_of_another_is_told_of_that_one(self, project: Path) -> None:
        held = _held(project, _PORTS)

        message = self._refused(project, [_NEW_PORT_CREATED], _PORTS, [*held, held[0]], IMMUTABLE_FIELD)

        assert message.startswith("state each member once")
        assert message.index('to keep {"member": "pNew"}') < message.index("leave out its create")
        assert "to add" not in message

    def test_an_emptied_collection_names_the_remove_second(self, project: Path) -> None:
        """Spelled out empty, it may be a drop the client wants or a list it did not read."""
        run = _below(_SWC, {"field": "runnables"}, {"member": "ExampleRun"})

        refused = _change_set(project, [_updated(run, {**_held(project, run), "events": []})])

        assert (refused["error"], refused["addresses"]) == (SCHEMA_VIOLATION, [_EVENTS])
        assert refused["message"].index("to keep ") == 0 < refused["message"].index("to drop it, remove it")


def _over(held: Any, stated: Any) -> Any:
    """*stated* with every field it leaves out as *held* has it, at any depth; list entries are paired by name."""
    if isinstance(held, dict) and isinstance(stated, dict):
        return {**held, **{name: _over(held.get(name), value) for name, value in stated.items()}}
    if isinstance(held, list) and isinstance(stated, list):
        named = {each["name"]: each for each in held if isinstance(each, dict) and "name" in each}
        return [
            _over(named.get(each["name"]), each) if isinstance(each, dict) and "name" in each else each
            for each in stated
        ]
    return stated


def _standing(project: Path, before: list[dict[str, Any]], address: dict[str, Any]) -> Any:
    """What *address* holds after the operations *before*, read in a copy of the project."""
    with tempfile.TemporaryDirectory() as scratch:
        copy = Path(shutil.copytree(project, Path(scratch) / "copy"))
        if before:
            engine_model.commit(copy, *before)
        return _held(copy, address)


def _sent_again(
    project: Path, refused: dict[str, Any], address: dict[str, Any], value: Any, *before: dict[str, Any]
) -> dict[str, Any]:
    """The ``update`` of a client that does what the refusal says and no more.

    *value* is the client's own, short as it was, with the one thing corrected the refusal found. What else is held
    is added only where the text asks for it, so a text that does not ask loses it here as it would in use. What the
    operations *before* it changed counts as held only where the text says so.
    """
    if REST_AS_HELD not in refused["message"]:
        return _updated(address, value)
    earlier = list(before) if EARLIER_CHANGES in refused["message"] else []
    return _updated(address, _over(_standing(project, earlier, address), value))


def _results(project: Path, operations: list[dict[str, Any]]) -> list[Any]:
    """What *operations* leave changed: each delta entry's operation, address and new value, a minted ``uuid`` aside."""
    answer = _change_set(project, operations)
    assert answer.get("status") == "staged", answer
    entries = [(entry["operation"], entry["address"], _without_uuid(entry.get("after"))) for entry in answer["delta"]]
    return sorted(entries, key=json.dumps)


def _without_uuid(value: Any) -> Any:
    return {name: item for name, item in value.items() if name != "uuid"} if isinstance(value, dict) else value


_RUN = _below(_SWC, {"field": "runnables"}, {"member": "ExampleRun"})
_VALUE = _below(_ELEMENTS, {"member": "value"})
_OUT = _below(_PORTS, {"member": "pOut"})
_NEW = _below(_PORTS, {"member": "pNew"})
_CONVERSION = _field({"layer": "application_types", "element": "Scaled_T"}, "conversion")

#: The client's values: the one or two fields it changes, and those the schema requires.
_SHORT_RUN = {"name": "ExampleRun", "min_start_interval": 0.02}
_SHORT_VALUE = {"name": "value", "implementation_type": "float32", "init": 1}
_SHORT_OUT = {"name": "pOut", "direction": "provide", "interface": "IExample", "description": "Changed."}
_SHORT_NEW = {"name": "pNew", "direction": "provide", "interface": "IExample"}
_WITHOUT_REQUIRED = {"name": "pOut", "description": "Changed."}
_SHORT_BUDGET = {"name": "ExampleRun", "wcet": "5us", "wcet_type": "gross"}
(_SPEED,) = _elements_created("speed")

_INTERVAL = [(_field(_RUN, "min_start_interval"), 0.02)]
_BUDGET = [(_field(_RUN, name), _SHORT_BUDGET[name]) for name in ("wcet", "wcet_type")]
_INIT = [(_field(_VALUE, "init"), 1)]
_TEXT = [(_field(_OUT, "description"), "Changed.")]
_FACTOR = [(_field(_CONVERSION, "factor"), 2.0)]


class _Refused(NamedTuple):
    """A refused operation, and what its client sends next: *value* at *at*, by default the operation's address.

    *asked* is each field the client wanted changed, with its value. *before* are the operations that stand before the
    refused one, *added* those the advice puts there.
    """

    operation: dict[str, Any]
    value: Any
    asked: list[tuple[dict[str, Any], Any]]
    code: str = SCHEMA_VIOLATION
    before: tuple[dict[str, Any], ...] = ()
    added: tuple[dict[str, Any], ...] = ()
    at: dict[str, Any] | None = None


_SENT_AGAIN = {
    "a-collection-left-out": _Refused(_updated(_RUN, _SHORT_RUN), _SHORT_RUN, _INTERVAL),
    "two-tied-fields-and-a-collection-left-out": _Refused(_updated(_RUN, _SHORT_BUDGET), _SHORT_BUDGET, _BUDGET),
    "a-collection-left-out-in-a-list": _Refused(
        _updated(_field(_SWC, "runnables"), [_SHORT_RUN]), [_SHORT_RUN], _INTERVAL
    ),
    "no-identity": _Refused(_updated(_RUN, {"min_start_interval": 0.02}), _SHORT_RUN, _INTERVAL, code=IMMUTABLE_FIELD),
    "no-identity-in-a-list": _Refused(
        _updated(_ELEMENTS, [{"implementation_type": "float32", "init": 1}]),
        [_SHORT_VALUE],
        _INIT,
        code=IMMUTABLE_FIELD,
    ),
    "a-created-entry-forgotten": _Refused(
        _updated(_ELEMENTS, [_SHORT_VALUE]), [_SHORT_VALUE, _SPEED["value"]], _INIT, before=(_SPEED,)
    ),
    "a-held-entry-forgotten": _Refused(_updated(_PORTS, [_SHORT_OUT]), [_SHORT_OUT, {"name": "pNew"}], _TEXT),
    "a-held-entry-dropped": _Refused(_updated(_PORTS, [_SHORT_OUT]), [_SHORT_OUT], _TEXT, added=(_removed(_NEW),)),
    "a-removed-entry-stated-again": _Refused(
        _updated(_PORTS, [_SHORT_OUT, _SHORT_NEW]), [_SHORT_OUT], _TEXT, before=(_removed(_NEW),)
    ),
    "a-new-entry": _Refused(
        _updated(_ELEMENTS, [_SHORT_VALUE, _SPEED["value"]]), [_SHORT_VALUE, _SPEED["value"]], _INIT, added=(_SPEED,)
    ),
    "a-new-entry-in-place-of-a-forgotten-one": _Refused(
        _updated(_ELEMENTS, [_SPEED["value"]]),
        [{"name": "value"}, _SPEED["value"]],
        [],
        code=IMMUTABLE_FIELD,
        added=(_SPEED,),
    ),
    "an-entry-stated-twice": _Refused(_updated(_ELEMENTS, [_SHORT_VALUE] * 2), [_SHORT_VALUE], _INIT),
    "an-undeclared-field": _Refused(
        _updated(_VALUE, {**_SHORT_VALUE, "unitt": "m"}), _SHORT_VALUE, _INIT, code=UNKNOWN_FIELD
    ),
    "a-required-field-left-out": _Refused(_updated(_OUT, _WITHOUT_REQUIRED), _SHORT_OUT, _TEXT),
    "a-required-field-left-out-in-a-list": _Refused(
        _updated(_PORTS, [_WITHOUT_REQUIRED, _SHORT_NEW]), [_SHORT_OUT, _SHORT_NEW], _TEXT
    ),
    "another-uuid": _Refused(
        _updated(_VALUE, {**_SHORT_VALUE, "uuid": "DCE:new"}), _SHORT_VALUE, _INIT, code=IMMUTABLE_FIELD
    ),
    "a-cleared-uuid-in-a-list": _Refused(
        _updated(_ELEMENTS, [{**_SHORT_VALUE, "uuid": None}]), [_SHORT_VALUE], _INIT, code=IMMUTABLE_FIELD
    ),
    "an-undeclared-field-of-an-object": _Refused(
        _updated(_CONVERSION, {"factor": 2.0, "scale": 2.0}), {"factor": 2.0}, _FACTOR, code=UNKNOWN_FIELD
    ),
    "a-create-at-an-object": _Refused(_created(_CONVERSION, {"factor": 2.0}), {"factor": 2.0}, _FACTOR),
    "a-create-at-a-tied-field": _Refused(_created(_field(_RUN, "wcet"), "5us"), _SHORT_BUDGET, _BUDGET, at=_RUN),
    "an-update-of-a-tied-field": _Refused(_updated(_field(_RUN, "wcet"), "5us"), _SHORT_BUDGET, _BUDGET, at=_RUN),
}


class TestAnUpdateSentAgainKeepsTheRest:
    """After a refusal its client corrects one thing and sends the value again, and loses nothing it did not mention.

    The client's value states few fields, at members whose other fields hold more than their defaults. Such a field
    left out goes back to its default with no refusal, so only the text of the refusal before it can keep it.
    """

    @pytest.fixture
    def filled(self, project: Path) -> Path:
        run = {"concurrent": True, "description": "Reads the sensor.", "symbol": "Example_Run"}
        scaled: dict[str, Any] = {"name": "Scaled_T", "kind": "application_type", "unit": "Celsius"}
        scaled["conversion"] = {"factor": 0.5, "offset": 5.0}
        engine_model.commit(
            project,
            *(_updated(_field(_RUN, name), value) for name, value in run.items()),
            _updated(_field(_VALUE, "description"), "Kept."),
            _updated(_field(_OUT, "observed_interface"), "IExample"),
            *_port_created("pNew"),
            _UNIT_CREATED,
            _create("application_types", scaled),
        )
        return project

    @pytest.mark.parametrize("case", [pytest.param(case, id=name) for name, case in _SENT_AGAIN.items()])
    def test_only_what_was_asked_changes(self, filled: Path, case: _Refused) -> None:
        refused = _change_set(filled, [*case.before, case.operation])
        assert refused.get("error") == case.code, refused

        given = [*case.before, *case.added]
        again = _sent_again(filled, refused, case.at or case.operation["address"], case.value)

        asked = [("update", address, value) for address, value in case.asked]
        expected = [*(_results(filled, given) if given else []), *asked]
        assert _results(filled, [*given, again]) == sorted(expected, key=json.dumps)

    def test_the_one_entry_removed_and_stated_again_is_kept_as_it_was(self, filled: Path) -> None:
        """The list holds nothing after the removes, and the model does once they are left out."""
        removes = [_removed(_OUT), _removed(_NEW)]
        refused = _change_set(filled, [*removes, _updated(_PORTS, [_SHORT_OUT])])
        assert refused["message"].index("to keep it, leave out its remove") > 0

        again = _sent_again(filled, refused, _PORTS, [_SHORT_OUT])

        kept = _results(filled, [removes[1], again])
        assert kept == [*_results(filled, removes[1:]), ("update", *_TEXT[0])]

    @pytest.mark.parametrize("stated", [_SHORT_RUN, {"min_start_interval": 0.02}], ids=["a-collection", "the-identity"])
    def test_the_field_s_own_address_comes_first(self, filled: Path, stated: dict[str, Any]) -> None:
        message = _change_set(filled, [_updated(_RUN, stated)])["message"]

        verb, path = _advised(message.replace("<name>", '"min_start_interval"'))

        assert message.index("[{") < message.index(REST_AS_HELD) and "remove" not in message
        followed = {"operation": verb, "address": {**_RUN, "path": path}, "value": 0.02}
        assert _results(filled, [followed]) == [("update", *_INTERVAL[0])]

    def test_a_create_and_a_plain_field_are_not_told_of_a_rest(self, filled: Path) -> None:
        """Nothing is there that the corrected value could clear."""
        for operation in (
            _created(_below(_PORTS, {"member": "pOther"}), {"name": "pOther"}),
            _updated(_field(_OUT, "direction"), "sideways"),
        ):
            assert REST_AS_HELD not in _change_set(filled, [operation])["message"]

    def test_another_identity_takes_the_rest_along(self, filled: Path) -> None:
        earlier = _updated(_field(_NEW, "satisfies"), [])
        described = _updated(_field(_NEW, "description"), "Earlier.")
        changes = {"name": "pOther", "observed_interface": "IExample"}

        refused = _change_set(filled, [earlier, described, _updated(_NEW, changes)])

        assert (refused["error"], refused["addresses"]) == (IMMUTABLE_FIELD, [_NEW])
        assert refused["message"].index("create a copy of it") < refused["message"].index("remove this one")
        before = [described] if EARLIER_CHANGES in refused["message"] else []
        copied = {**_without_uuid(_standing(filled, before, _NEW)), **changes}
        assert copied["description"] == "Earlier."
        delta = _results(filled, [described, _created(_below(_PORTS, {"member": "pOther"}), copied), _removed(_NEW)])
        (created,) = (value for verb, _, value in delta if verb == "create")
        assert created == copied

    def test_an_earlier_update_of_the_member_stays(self, filled: Path) -> None:
        earlier = _updated(_field(_VALUE, "description"), "Earlier.")
        refused = _change_set(filled, [earlier, _updated(_VALUE, {**_SHORT_VALUE, "unitt": "m"})])

        again = _sent_again(filled, refused, _VALUE, _SHORT_VALUE, earlier)

        asked = [("update", _field(_VALUE, "description"), "Earlier."), ("update", *_INIT[0])]
        assert _results(filled, [earlier, again]) == sorted(asked, key=json.dumps)


_SPEED_DESCRIBED = _created(_SPEED["address"], {**_SPEED["value"], "description": "Keep this"})
_SHORT_SPEED = {**_SPEED["value"], "init": 1}


class TestWhatAnEarlierCreateStatesStays:
    """A later operation on what this change set created is moved into that ``create`` or sent again after it.

    The create states more than the later value. Followed with that value alone, the advice would drop the rest.
    """

    def test_a_new_name_goes_into_it_and_every_later_operation_follows(self, project: Path) -> None:
        described = _updated(_field(_SPEED["address"], "description"), "Earlier.")
        refused = _change_set(
            project, [_SPEED_DESCRIBED, described, _updated(_field(_SPEED["address"], "name"), "pace")]
        )
        assert refused["error"] == IMMUTABLE_FIELD and "in every reference to it" in refused["message"]

        kept = _SPEED_DESCRIBED["value"] if REST_OF_THE_CREATE in refused["message"] else _SPEED["value"]
        moved = _created(_below(_ELEMENTS, {"member": "pace"}), {**kept, "name": "pace"})

        ((_, _, value),) = _results(project, [moved])
        assert value["description"] == "Keep this"
        ((_, _, value),) = _results(project, [moved, *_respelled([described], "speed", "pace")])
        assert value["description"] == "Earlier."
        assert _change_set(project, [moved, described])["error"] == BROKEN_REFERENCE

    def test_a_replacement_by_another_member_is_only_refused(self, project: Path) -> None:
        """Moved into the create, its other values would be overwritten by an update that stands between."""
        described = _updated(_field(_SPEED["address"], "description"), "Earlier.")
        other = {**_SHORT_SPEED, "name": "pace", "description": "Later."}

        refused = _change_set(project, [_SPEED_DESCRIBED, described, _updated(_SPEED["address"], other)])

        assert (refused["error"], refused["addresses"]) == (IMMUTABLE_FIELD, [_SPEED["address"]])
        assert refused["message"].startswith("the replacement carries a different identity")
        assert "create of" not in refused["message"] and "copy" not in refused["message"]

    @pytest.mark.parametrize("whole_list", [False, True], ids=["the-member", "the-list-around-it"])
    @pytest.mark.parametrize(
        ("added", "code"),
        [({"unitt": "m"}, UNKNOWN_FIELD), ({"uuid": "DCE:taken"}, IDENTITY_CONFLICT)],
        ids=["an-undeclared-field", "a-taken-uuid"],
    )
    def test_what_is_sent_again_after_it(
        self, project: Path, whole_list: bool, added: dict[str, Any], code: str
    ) -> None:
        engine_model.commit(project, _create("units", {"name": "Kelvin", "uuid": "DCE:taken"}))
        address = _ELEMENTS if whole_list else _SPEED["address"]
        held = _held(project, _ELEMENTS)
        wrong, right = {**_SHORT_SPEED, **added}, _SHORT_SPEED
        later = _updated(address, [*held, wrong] if whole_list else wrong)
        refused = _change_set(project, [_SPEED_DESCRIBED, later])
        assert refused["error"] == code

        again = _sent_again(project, refused, address, [*held, right] if whole_list else right, _SPEED_DESCRIBED)

        ((_, _, value),) = _results(project, [_SPEED_DESCRIBED, again])
        assert (value["init"], value["description"]) == (1, "Keep this")

    def test_an_entry_the_list_forgot_is_stated_as_the_change_set_holds_it(self, project: Path) -> None:
        described = _updated(_field(_SPEED["address"], "description"), "Earlier.")
        held = _held(project, _ELEMENTS)
        refused = _change_set(project, [_SPEED_DESCRIBED, described, _updated(_ELEMENTS, held)])
        assert "as this change set holds it" in refused["message"]

        stated = [*held, _SPEED["value"]]
        again = _sent_again(project, refused, _ELEMENTS, stated, _SPEED_DESCRIBED, described)

        ((_, _, value),) = _results(project, [_SPEED_DESCRIBED, described, again])
        assert value["description"] == "Earlier."

    def test_the_remove_of_an_equal_event_is_not_given_up_with_the_create(self, project: Path) -> None:
        event = {"type": "timing", "period": 0.01}
        at = _below(_EVENTS, {"member": event})
        empty = _updated(_EVENTS, [])

        refused = _change_set(project, [_created(at, event), _removed(at), empty])

        assert "leave out its create" in refused["message"] and "other operation" not in refused["message"]
        assert _change_set(project, [_removed(at), empty])["status"] == "staged"


class TestACreateAtATakenIdentityNamesWhatChangesTheHolder:
    """What holds the identity is changed by an ``update``, whether the model or this change set created it."""

    @staticmethod
    def _refused(project: Path, operations: list[dict[str, Any]]) -> str:
        refused = _change_set(project, operations)
        assert (refused["error"], refused["addresses"]) == (IDENTITY_CONFLICT, [operations[-1]["address"]])
        return refused["message"]

    @pytest.mark.parametrize(
        ("address", "changed", "steps", "value", "another"),
        [
            pytest.param(
                _UNREFERENCED, {"description": "x"}, [{"field": "description"}], "x", "another 'name'", id="an-element"
            ),
            pytest.param(
                _CONSUMER_PORT, {"description": "x"}, [{"field": "description"}], "x", "another one", id="a-member"
            ),
            pytest.param(_below(_MEMORY, {"key": "RAM0"}), 1024, [], 1024, "another key", id="a-map-key"),
        ],
    )
    def test_what_the_model_holds_is_updated(
        self,
        project: Path,
        address: dict[str, Any],
        changed: Any,
        steps: list[dict[str, Any]],
        value: Any,
        another: str,
    ) -> None:
        held = _held(project, address)
        new = {**held, **changed} if isinstance(held, dict) else changed

        message = self._refused(project, [_created(address, new)])

        parts = ("to change ", "update ", another, "a create never overwrites")
        places = [message.index(part) for part in parts]
        assert places == sorted(places) and places[0] == 0
        update = {"operation": "update", "address": _below(address, *steps), "value": value}
        assert _change_set(project, [update])["status"] == "staged"

    @pytest.mark.parametrize(
        ("address", "field", "value"),
        [(_SWC, "group", "z"), (_INTERFACE, "kind", "client_server")],
        ids=["group", "kind"],
    )
    def test_a_field_no_change_set_changes_is_excepted(
        self, project: Path, address: dict[str, Any], field: str, value: str
    ) -> None:
        message = self._refused(project, [_created(address, {"name": address["element"], field: value})])

        assert (
            message.index("update the field") < message.index(f"`{field}`") < message.index("change in no change set")
        )
        assert _change_set(project, [_updated(_field(address, field), value)])["error"] == IMMUTABLE_FIELD

    @pytest.mark.parametrize(
        ("created", "steps", "values"),
        [
            pytest.param(
                [{**_UNIT_CREATED, "value": {"name": "Celsius", "description": "a"}}],
                [{"field": "description"}],
                ("b", "c"),
                id="an-element",
            ),
            pytest.param(_port_created("pNew"), [{"field": "description"}], ("b", "c"), id="a-member"),
            pytest.param(_memory_created("RAM1"), [], (64, 32), id="a-map-key"),
        ],
    )
    def test_what_the_change_set_created_is_updated_in_the_place_of_the_second_create(
        self, project: Path, created: list[dict[str, Any]], steps: list[dict[str, Any]], values: tuple[Any, Any]
    ) -> None:
        """An update between the two creates stays before the later value, so that one wins as it was sent to."""
        taken = created[-1]["address"]
        target = _below(taken, *steps)
        between, later = (_updated(target, value) for value in values)
        short = {"name": created[-1]["value"]["name"], "description": "c"} if steps else values[1]

        message = self._refused(project, [*created, between, _created(taken, short)])

        assert message.startswith("to change ") and "in this change set" not in message
        verb, path = _advised(message.replace("<name>", '"description"')) if steps else ("update", taken["path"])
        assert (verb, path) == ("update", target["path"])
        stated = {**created[-1]["value"], "description": "c"} if steps else values[1]
        whole = [*created[:-1], {**created[-1], "value": stated}]
        assert _results(project, [*created, between, later]) == _results(project, whole)

    def test_a_field_that_holds_an_object_keeps_the_rest_of_it(self, project: Path) -> None:
        ranged = {"layer": "application_types", "element": "Range_T"}
        value = {"name": "Range_T", "kind": "application_type", "range": {"min": 0, "max": 100}}
        engine_model.commit(project, _create("application_types", value))
        refused = _change_set(project, [_created(ranged, {**value, "range": {"min": 1}})])
        assert refused["error"] == IDENTITY_CONFLICT

        again = _sent_again(project, refused, _field(ranged, "range"), {"min": 1})

        assert _results(project, [again]) == [("update", _field(ranged, "range", "min"), 1)]

    def test_a_member_that_is_all_identity_is_offered_no_update(self, project: Path) -> None:
        engine_model.commit(project, *_AREAS_CREATED, _ENTRY_CREATED)

        message = self._refused(project, [_ENTRY_CREATED])

        assert message.startswith("leave this create out") and "update" not in message
        other = _created(_below(_AREA_ENTRIES, {"member": "EB"}), {"area": "EB"})
        assert _change_set(project, [other])["status"] == "staged"


def test_an_unknown_operation_names_the_rename_in_the_order_the_engine_takes(project: Path) -> None:
    message = _change_set(project, [{"operation": "rename", "address": _UNREFERENCED}])["message"]

    advice = message[message.index("A rename is ") :]
    assert advice.index("a create") < advice.index("reference updates") < advice.index("a remove")
    assert _change_set(project, _rename(project))["status"] == "staged"


class TestTheSameIdentityRefusalIsExecuted:
    """The advice of a remove and a create at one identity, in either order, is staged."""

    _RUN = _below(_SWC, {"field": "runnables"}, {"member": "ExampleRun"})
    _MEMORY = _below(_SWC, {"field": "memory"}, {"key": "RAM0"})

    @staticmethod
    def _refused(project: Path, operations: list[dict[str, Any]]) -> str:
        refused = _change_set(project, operations)
        assert (refused["error"], refused["addresses"]) == (IDENTITY_CONFLICT, [operations[-1]["address"]])
        return refused["message"]

    @pytest.mark.parametrize(
        ("address", "changed", "field", "value"),
        [
            pytest.param(_UNREFERENCED, {"description": "x"}, [{"field": "description"}], "x", id="an-element"),
            pytest.param(_RUN, {"description": "x"}, [{"field": "description"}], "x", id="a-member"),
            pytest.param(_MEMORY, 1024, [], 1024, id="a-map-entry"),
        ],
    )
    def test_what_changes_is_updated_at_its_own_address(
        self, project: Path, address: dict[str, Any], changed: Any, field: list[dict[str, Any]], value: Any
    ) -> None:
        held = _held(project, address)
        new = {**held, **changed} if isinstance(held, dict) else changed
        remove = {"operation": "remove", "address": address}

        message = self._refused(project, [remove, {"operation": "create", "address": address, "value": new}])

        assert message.startswith("leave both operations out, and update what changes")
        assert message.index("create a copy at the new one") < message.index("then remove the old one")
        update = {"operation": "update", "address": _below(address, *field), "value": value}
        assert _change_set(project, [update])["status"] == "staged"
        assert _change_set(project, _rename(project))["status"] == "staged"

    def test_fields_that_go_together_are_sent_in_one_update(self, project: Path) -> None:
        engine_model.commit(project, _updated(_field(_RUN, "description"), "Kept."))
        new = {**_held(project, _RUN), **_SHORT_BUDGET}
        refused = _change_set(project, [_removed(_RUN), _created(_RUN, new)])
        assert refused["error"] == IDENTITY_CONFLICT

        again = _sent_again(project, refused, _RUN, _SHORT_BUDGET)

        assert _results(project, [again]) == sorted((("update", *each) for each in _BUDGET), key=json.dumps)

    def test_an_event_of_the_replaced_element_is_exchanged_at_its_own_address(self, project: Path) -> None:
        """An event's fields are declared immutable, and yet a change set changes one: by a create and a remove."""
        held = _held(project, _SWC)
        events = next(run for run in held["runnables"] if run["name"] == "ExampleRun")["events"]
        next(event for event in events if event.get("period") == 0.01)["period"] = 0.02
        remove = {"operation": "remove", "address": _SWC}

        message = self._refused(project, [remove, {"operation": "create", "address": _SWC, "value": held}])

        assert "an event's is its whole value" in message
        assert "(a component's `group` and an element's `kind` change in no change set)" in message
        assert "immutable" not in message
        new = {"operation": "create", "address": _below(_EVENTS, {"member": _TIMING_20MS}), "value": _TIMING_20MS}
        assert _change_set(project, [new, {"operation": "remove", "address": _EVENT}])["status"] == "staged"

    def test_what_the_change_set_itself_created_is_left_out(self, project: Path) -> None:
        port = _below(_SWC, {"field": "ports"}, {"member": "pNew"})
        value = {"name": "pNew", "direction": "provide", "interface": "IExample"}

        message = self._refused(
            project,
            [
                _OTHER,
                {"operation": "create", "address": port, "value": value},
                {"operation": "update", "address": _field(port, "description"), "value": "x"},
                {"operation": "remove", "address": port},
            ],
        )

        parts = (
            "to have nothing there",
            "leave out every operation",
            "to keep what is created",
            "leave out this remove",
        )
        places = [message.index(part) for part in parts]
        assert places == sorted(places) and places[0] == 0
        assert "update" not in message and "new one" not in message
        assert _delta(project, _OTHER) == _changes([_OTHER])
        kept = [_created(port, value), _updated(_field(port, "description"), "x")]
        assert _delta(project, *kept) == _changes(kept[:1])


class TestARemoveWithAValueIsExecuted:
    """Each half of the advice a ``remove`` with a ``value`` gets: to remove, and to replace a list member."""

    def test_the_remove_is_staged_without_its_value_and_after_the_create_of_another(self, project: Path) -> None:
        elements = _field(_INTERFACE, "data_elements")
        new = {"name": "speed", "implementation_type": "float32"}
        create = {"operation": "create", "address": _below(elements, {"member": "speed"}), "value": new}
        last = {"operation": "remove", "address": _below(elements, {"member": "value"})}
        for remove, following in (({"operation": "remove", "address": _UNREFERENCED}, []), (last, [create])):
            refused = _change_set(project, [{**remove, "value": new}])
            assert (refused["response"], refused["error"]) == ("error", SCHEMA_VIOLATION)
            assert "to remove what the address names, leave `value` out: " in refused["message"]
            assert "create the new one, then remove the old one" in refused["message"]
            assert _change_set(project, [*following, remove])["status"] == "staged"
