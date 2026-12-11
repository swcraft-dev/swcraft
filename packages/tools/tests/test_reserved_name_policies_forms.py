"""The write path refuses a reserved or invalid name before anything reaches disk.

The eighth form and the access-point forms, against the guards and against the minting policies, and the
case fold.

Refusing at generation time alone would let an MCP call report success and leave a written file
``check-model`` refuses. The write-path classes therefore assert that the call is refused and that it
wrote **nothing**.
"""

from __future__ import annotations

import re
from itertools import islice
from pathlib import Path
from typing import Any

import pytest
import yaml
from engine_model import (
    FLOAT32_BASE,
    commit,
    commit_on_scaffold,
    complete_component,
    create,
    float32_types,
    root_member,
    sender_receiver,
    update,
)
from engine_refusal import refused as engine_refused
from fixed_uuids import without_uuids
from model_builders import write_root_composition
from model_files import write_model_element
from reserved_name_support import (
    ACCESS_BUDGET,
    ACCESS_LIST_OF,
    APP_VIEW_SUFFIX,
    BAD_NAME,
    FLOAT32,
    IMPL_SUFFIX,
    JOINT_BUDGET,
    WRITER_RESERVED_SUFFIXES,
    application_data_type,
    enum_data_type,
    import_into_fresh_project,
    import_onto_the_scaffold,
    layered_model_root,
    reconcile_elements,
    refused,
    seed_float32,
    seed_swc,
    swc_document,
    write_yaml,
)
from swcraft_tools.arxml_import import (
    ImportedSwc,
    NameCollisionError,
    PathRegistry,
    free_name,
    identifier_violations,
    reconcile,
    reserved_data_type_names,
    reserved_interface_names,
    reserved_swc_names,
)
from swcraft_tools.arxml_import.registry import RENAME_SUFFIX
from swcraft_tools.identifier import MAX_IDENTIFIER_LENGTH, REASON_LENGTH, REASON_PATTERN, check_identifier
from swcraft_tools.reader import read_data_types, read_layer, read_swc_model
from swcraft_tools.schema import (
    CSArgument,
    CSInterface,
    CSOperation,
    DataElement,
    Port,
    Runnable,
    SRInterface,
    SWComponent,
)
from swcraft_tools.validator import (
    check_cross_layer_consistency,
    check_identifier_conformance,
    check_init_conformance,
    data_type_layer,
    suggest_identifier,
)
from swcraft_tools.writer import (
    generate_arxml,
)
from swcraft_tools.writer.arxml_generation import (
    COMPU_METHOD_SUFFIX,
    COMPU_SUFFIX,
    IMPLEMENTATION_SUFFIX,
    INIT_CONSTANT_SUFFIX,
    INIT_EVENT_PREFIX,
    INTERNAL_BEHAVIOR_SUFFIX,
    OPERATION_EVENT_PREFIX,
    RANGE_SUFFIX,
    READ_ACCESS_PREFIX,
    TIMING_EVENT_PREFIX,
    TIMING_SUFFIX,
    UNIT_SUFFIX,
    WRITE_ACCESS_PREFIX,
    access_point_name,
    init_constant_name,
)
from swcraft_tools.writer.elements import write_element
from swcraft_tools.writer.write_checks import ReservedNameError

# ---------------------------------------------------------------------------
# The write path refuses before anything reaches disk
# ---------------------------------------------------------------------------


def _refused_write(call, root: Path) -> str:
    """Call *call*, expect a refusal, and assert the model tree is unchanged.

    A refused call must leave no state ``check-model`` refuses.
    """
    before = (
        sorted((path.relative_to(root) for path in root.rglob("*")), key=lambda path: path.as_posix())
        if root.exists()
        else []
    )
    with pytest.raises(ValueError) as excinfo:
        call()
    after = (
        sorted((path.relative_to(root) for path in root.rglob("*")), key=lambda path: path.as_posix())
        if root.exists()
        else []
    )
    assert after == before, "a refused mutation must write nothing"
    return str(excinfo.value)


def _writable_root(tmp_path: Path) -> Path:
    """A model root whose layer directories the writes create."""
    root = tmp_path / "model"
    root.mkdir(parents=True)
    return root


def _engine_project(tmp_path: Path) -> Path:
    """A project holding the scaffold, ``float32`` and the interface ``ISensor``, committed through the engine."""
    commit_on_scaffold(tmp_path / "model", *float32_types(), sender_receiver("ISensor", "value", "float32"))
    return tmp_path


def _component(name: str, **fields: Any) -> dict[str, Any]:
    """The ``create`` of an application component in the group ``sensors``."""
    return create("swc", name, complete_component({"name": name, "type": "application", "group": "sensors", **fields}))


def _runnable(component: str, name: str, **fields: Any) -> dict[str, Any]:
    """The ``create`` of a runnable inside *component*."""
    return create("swc", component, {"name": name, **fields}, [{"field": "runnables"}, {"member": name}])


def _event(component: str, runnable: str, event: dict[str, Any]) -> dict[str, Any]:
    """The ``create`` of *event* on *runnable* of *component*."""
    path = [{"field": "runnables"}, {"member": runnable}, {"field": "events"}, {"member": event}]
    return create("swc", component, event, path)


def _interface(name: str, **fields: Any) -> dict[str, Any]:
    """The ``create`` of the interface *name* carrying *fields* (its ``kind`` among them)."""
    return create("interfaces", name, {"name": name, **fields})


def _element_address(layer: str, element: str, *steps: dict[str, Any]) -> dict[str, Any]:
    """An address the engine names: an element, or a member's field inside it."""
    address: dict[str, Any] = {"layer": layer, "element": element}
    if steps:
        address["path"] = list(steps)
    return address


class TestEveryCreatorRefusesANonConformingName:
    """Each top-level element whose name is a ``SHORT-NAME`` — note there are **two** interface kinds.

    A client-server interface is created under the same layer as a sender-receiver one, so a guard on the
    sender-receiver kind alone would leave the client-server surface open. Each refusal is the engine's
    ``invalid-identifier`` at the element, the model left as it was and one rejection record appended.
    """

    def test_a_component(self, tmp_path: Path) -> None:
        project = _engine_project(tmp_path)

        response = engine_refused(project, _component(BAD_NAME))

        assert response["error"] == "invalid-identifier"
        assert response["addresses"] == [_element_address("swc", BAD_NAME)]
        assert f"'{BAD_NAME}'" in response["message"]
        assert REASON_PATTERN in response["message"]

    def test_a_sender_receiver_interface(self, tmp_path: Path) -> None:
        project = _engine_project(tmp_path)
        data_elements = [{"name": "value", "implementation_type": "float32"}]

        response = engine_refused(project, _interface("I Sensor", kind="sender_receiver", data_elements=data_elements))

        assert response["error"] == "invalid-identifier"
        assert response["addresses"] == [_element_address("interfaces", "I Sensor")]

    def test_a_client_server_interface(self, tmp_path: Path) -> None:
        project = _engine_project(tmp_path)

        response = engine_refused(project, _interface("I Ctl", kind="client_server", operations=[{"name": "Do"}]))

        assert response["error"] == "invalid-identifier"
        assert response["addresses"] == [_element_address("interfaces", "I Ctl")]

    def test_a_base_type(self, tmp_path: Path) -> None:
        project = _engine_project(tmp_path)
        value = {**FLOAT32_BASE, "name": "my type"}

        response = engine_refused(project, create("base_types", "my type", value))

        assert response["error"] == "invalid-identifier"
        assert response["addresses"] == [_element_address("base_types", "my type")]

    def test_a_connector(self, tmp_path: Path) -> None:
        """Refused on the name, whatever its endpoints resolve to."""
        project = _engine_project(tmp_path)
        ends = {"from": {"swc": "Producer", "port": "Out"}, "to": {"swc": "Consumer", "port": "In"}}

        response = engine_refused(project, create("connectors", "My Connector", {"name": "My Connector", **ends}))

        assert response["error"] == "invalid-identifier"
        assert response["addresses"] == [_element_address("connectors", "My Connector")]
        assert "'My Connector'" in response["message"]
        assert REASON_PATTERN in response["message"]


class TestTheNestedNamesOneCallWrites:
    """One element carries more than one ``SHORT-NAME``.

    A legal interface name with an illegal operation argument is still an invalid document, so each nested
    name is refused too, and the engine's address names the member whose name is refused.
    """

    def test_a_sender_receiver_data_element(self, tmp_path: Path) -> None:
        project = _engine_project(tmp_path)
        data_elements = [{"name": "my value", "implementation_type": "float32"}]

        response = engine_refused(
            project, _interface("ISensorTwo", kind="sender_receiver", data_elements=data_elements)
        )

        assert response["error"] == "invalid-identifier"
        assert response["addresses"] == [
            _element_address(
                "interfaces", "ISensorTwo", {"field": "data_elements"}, {"member": "my value"}, {"field": "name"}
            )
        ]

    def test_a_client_server_operation(self, tmp_path: Path) -> None:
        project = _engine_project(tmp_path)

        response = engine_refused(project, _interface("ICtl", kind="client_server", operations=[{"name": "do it"}]))

        assert response["error"] == "invalid-identifier"
        assert response["addresses"] == [
            _element_address("interfaces", "ICtl", {"field": "operations"}, {"member": "do it"}, {"field": "name"})
        ]

    def test_a_client_server_operation_argument(self, tmp_path: Path) -> None:
        """The deepest nested name the client-server shape carries."""
        project = _engine_project(tmp_path)
        argument = {"name": "in.value", "direction": "in", "implementation_type": "float32"}

        response = engine_refused(
            project, _interface("ICtl", kind="client_server", operations=[{"name": "Do", "arguments": [argument]}])
        )

        assert response["error"] == "invalid-identifier"
        assert response["addresses"] == [
            _element_address(
                "interfaces",
                "ICtl",
                {"field": "operations"},
                {"member": "Do"},
                {"field": "arguments"},
                {"member": "in.value"},
                {"field": "name"},
            )
        ]

    def test_an_enum_literal(self, tmp_path: Path) -> None:
        project = _engine_project(tmp_path)
        value = {"name": "Gear_T", "kind": "enum", "literals": [{"name": "1st", "value": 0}]}

        response = engine_refused(project, create("application_types", "Gear_T", value))

        assert response["error"] == "invalid-identifier"
        assert response["addresses"] == [
            _element_address("application_types", "Gear_T", {"field": "literals"}, {"member": "1st"}, {"field": "name"})
        ]

    def test_a_record_field(self, tmp_path: Path) -> None:
        project = _engine_project(tmp_path)
        value = {"name": "Pose_T", "kind": "record", "fields": [{"name": "x pos", "type": "float32"}]}

        response = engine_refused(project, create("application_types", "Pose_T", value))

        assert response["error"] == "invalid-identifier"
        assert response["addresses"] == [
            _element_address("application_types", "Pose_T", {"field": "fields"}, {"member": "x pos"}, {"field": "name"})
        ]


class TestTheMemberCreatesInsideAComponent:
    """A port, a runnable or an event created inside a component that already exists.

    So "wrote nothing" here means the component's file is byte-identical afterwards, which the engine's
    refusal asserts for the whole model.
    """

    def test_a_port(self, tmp_path: Path) -> None:
        project = _engine_project(tmp_path)
        commit(project, _component("Sensor"))
        port = {"name": "my port", "direction": "provide", "interface": "ISensor"}

        response = engine_refused(project, create("swc", "Sensor", port, [{"field": "ports"}, {"member": "my port"}]))

        assert response["error"] == "invalid-identifier"
        assert response["addresses"] == [
            _element_address("swc", "Sensor", {"field": "ports"}, {"member": "my port"}, {"field": "name"})
        ]

    def test_a_runnable(self, tmp_path: Path) -> None:
        project = _engine_project(tmp_path)
        commit(project, _component("Sensor"))

        response = engine_refused(project, _runnable("Sensor", "9run"))

        assert response["error"] == "invalid-identifier"
        assert response["addresses"] == [
            _element_address("swc", "Sensor", {"field": "runnables"}, {"member": "9run"}, {"field": "name"})
        ]

    def test_a_timing_event_on_a_runnable_whose_event_name_overflows(self, tmp_path: Path) -> None:
        """A runnable legal when created is refused an event whose ``TMT_`` name overflows."""
        runnable = "R" * (MAX_IDENTIFIER_LENGTH - len(TIMING_EVENT_PREFIX) + 1)
        assert check_identifier(runnable) is None
        project = _engine_project(tmp_path)
        commit(project, _component("Sensor"), _runnable("Sensor", runnable))

        response = engine_refused(project, _event("Sensor", runnable, {"type": "timing", "period": 0.01}))

        assert response["error"] == "invalid-identifier"
        assert f"{TIMING_EVENT_PREFIX}{runnable}" in response["message"]
        assert REASON_LENGTH in response["message"]

    def test_an_init_event_on_a_runnable_whose_event_name_overflows(self, tmp_path: Path) -> None:
        runnable = "R" * (MAX_IDENTIFIER_LENGTH - len(INIT_EVENT_PREFIX) + 1)
        project = _engine_project(tmp_path)
        commit(project, _component("Sensor"), _runnable("Sensor", runnable))

        response = engine_refused(project, _event("Sensor", runnable, {"type": "init"}))

        assert response["error"] == "invalid-identifier"
        assert f"{INIT_EVENT_PREFIX}{runnable}" in response["message"]

    def test_the_same_runnable_one_character_shorter_still_takes_an_event(self, tmp_path: Path) -> None:
        """The control: the guard is the length of the *emitted* name, not a new rule about runnables."""
        runnable = "R" * (MAX_IDENTIFIER_LENGTH - len(TIMING_EVENT_PREFIX))
        project = _engine_project(tmp_path)
        commit(project, _component("Sensor"), _runnable("Sensor", runnable))

        commit(project, _event("Sensor", runnable, {"type": "timing", "period": 0.01}))

        (sensor,) = (swc for swc in read_swc_model(str(project / "model")) if swc.name == "Sensor")
        assert [event.type for event in sensor.runnables[0].events] == ["timing"]


class TestTheGeneratedFormsAtWriteTime:
    """A declared name inside the limit can still produce an emitted one outside it.

    The write path says so when the name is chosen."""

    def test_a_component_whose_internal_behavior_form_is_too_long(self, tmp_path: Path) -> None:
        """At 112 characters ``_Implementation`` is legal and ``_InternalBehavior`` is not.

        The refusal names the emitted form and the declared name's allowance."""
        name = "S" * 112
        assert check_identifier(f"{name}{IMPLEMENTATION_SUFFIX}") is None
        project = _engine_project(tmp_path)

        response = engine_refused(project, _component(name))

        assert response["error"] == "invalid-identifier"
        assert response["addresses"] == [_element_address("swc", name)]
        assert f"{name}{INTERNAL_BEHAVIOR_SUFFIX}" in response["message"]
        assert f"at most {MAX_IDENTIFIER_LENGTH - len(INTERNAL_BEHAVIOR_SUFFIX)} characters" in response["message"]

    def test_a_component_whose_implementation_form_is_too_long(self, tmp_path: Path) -> None:
        name = "S" * (MAX_IDENTIFIER_LENGTH - len(IMPLEMENTATION_SUFFIX) + 1)
        project = _engine_project(tmp_path)

        response = engine_refused(project, _component(name))

        assert response["error"] == "invalid-identifier"
        assert response["addresses"] == [_element_address("swc", name)]
        assert f"{name}{IMPLEMENTATION_SUFFIX}" in response["message"]

    def test_a_base_type_at_the_retired_impl_length_is_accepted(self, tmp_path: Path) -> None:
        """A base type generates no form, so the engine commits it at the retired ``_impl`` length."""
        name = "P" * (MAX_IDENTIFIER_LENGTH - len(IMPL_SUFFIX) + 1)
        project = _engine_project(tmp_path)

        commit(project, create("base_types", name, {**FLOAT32_BASE, "name": name}))

        assert name in [dt.name for dt in read_layer(str(project / "model"), "base_types")]

    def test_an_enum_whose_compu_method_form_is_too_long(self, tmp_path: Path) -> None:
        name = "E" * (MAX_IDENTIFIER_LENGTH - len(COMPU_METHOD_SUFFIX) + 1)
        project = _engine_project(tmp_path)
        value = {"name": name, "kind": "enum", "literals": [{"name": "A", "value": 0}]}

        response = engine_refused(project, create("application_types", name, value))

        assert response["error"] == "invalid-identifier"
        assert f"{name}{COMPU_METHOD_SUFFIX}" in response["message"]
        assert f"{name}{IMPL_SUFFIX}" not in response["message"], "an enum has no implementation twin"

    def test_a_value_type_at_the_retired_app_view_length_is_accepted(self, tmp_path: Path) -> None:
        """A value type at the retired ``_AppView`` length is committed: no retired form is charged.

        The element it commits proves the guard is not merely silent about the emitted form.
        """
        name = "A" * (MAX_IDENTIFIER_LENGTH - len(APP_VIEW_SUFFIX) + 1)
        project = _engine_project(tmp_path)

        commit(
            project, create("implementation_types", name, {"name": name, "kind": "value_type", "base": "float32_base"})
        )

        assert name in [dt.name for dt in read_data_types(str(project / "model"))]

    def test_the_compu_method_collision_is_refused_in_both_directions(self, tmp_path: Path) -> None:
        """The ``_CompuMethod`` reservation holds whichever side is created first.

        Forward is the derived name created beside an existing enum; reverse is the enum created beside a name
        legal until that moment. The occupant is an application type, of the enum's own package: a form
        collides inside its owner's package only. Each refusal names the other side of the collision.
        """
        enum = {"name": "Mode", "kind": "enum", "literals": [{"name": "A", "value": 0}]}
        occupant = {"name": f"Mode{COMPU_METHOD_SUFFIX}", "kind": "application_type"}
        forward = _engine_project(tmp_path / "forward")
        commit(forward, create("application_types", "Mode", enum))
        reverse = _engine_project(tmp_path / "reverse")
        commit(reverse, create("application_types", occupant["name"], occupant))

        first = engine_refused(forward, create("application_types", occupant["name"], occupant))
        second = engine_refused(reverse, create("application_types", "Mode", enum))

        assert first["error"] == second["error"] == "consistency-violation"
        assert first["addresses"] == [_element_address("application_types", occupant["name"])]
        assert second["addresses"] == [_element_address("application_types", "Mode")]
        assert "'Mode'" in first["message"]
        assert f"'{occupant['name']}'" in second["message"]


class TestTheWritePathAndTheValidatorSayTheSameThing:
    """One rule, two readers, one advice for the name the caller must change.

    The reason constant and the suggested name are shared. The *sentence* differs
    deliberately: the validator points at a layer that holds the name, and the
    editing engine at the change set it has just refused.
    """

    def test_a_declared_name(self, tmp_path: Path) -> None:
        response = engine_refused(_engine_project(tmp_path / "engine"), _component(BAD_NAME))
        refusal = response["message"]

        seed_swc(layered_model_root(tmp_path / "hand_edited"), swc_document(BAD_NAME))
        issues = check_identifier_conformance(str(tmp_path / "hand_edited" / "model")).issues

        assert response["error"] == "invalid-identifier"
        assert len(issues) == 1, issues
        assert REASON_PATTERN in refusal and REASON_PATTERN in issues[0]
        assert suggest_identifier(BAD_NAME) in refusal and suggest_identifier(BAD_NAME) in issues[0]

    def test_a_generated_form(self, tmp_path: Path) -> None:
        name = "S" * 112
        response = engine_refused(_engine_project(tmp_path / "engine"), _component(name))
        refusal = response["message"]

        seed_swc(layered_model_root(tmp_path / "hand_edited"), swc_document(name))
        issues = check_identifier_conformance(str(tmp_path / "hand_edited" / "model")).issues

        budget = MAX_IDENTIFIER_LENGTH - len(INTERNAL_BEHAVIOR_SUFFIX)
        assert response["error"] == "invalid-identifier"
        assert len(issues) == 1, issues
        assert REASON_LENGTH in refusal and REASON_LENGTH in issues[0]
        assert f"at most {budget} characters" in refusal and f"at most {budget} characters" in issues[0]


# ---------------------------------------------------------------------------
# The eighth generated form, and the four guards that must agree
# ---------------------------------------------------------------------------


def _valued_interface(name: str, element_name: str, init: object | None = None) -> dict:
    """One sender-receiver interface with one data element, optionally valued."""
    element: dict = {"name": element_name, "implementation_type": "float32"}
    if init is not None:
        element["init"] = init
    return {"name": name, "kind": "sender_receiver", "data_elements": [element]}


def _interfaces_model(tmp_path: Path, *interfaces: dict) -> Path:
    """A model root carrying ``float32`` and *interfaces*, one file each.

    ``float32`` is a value type over ``float32_base``: a data element may not be
    typed by a base type."""
    root = layered_model_root(tmp_path)
    write_model_element(root, {**FLOAT32, "name": "float32_base"})
    write_model_element(root, {"name": "float32", "kind": "value_type", "base": "float32_base"})
    for iface in interfaces:
        write_yaml(root / "interfaces" / f"{iface['name']}.yaml", iface)
    return root


def _refused_interface(tmp_path: Path, interface_name: str, element_name: str) -> str:
    """The engine's ``invalid-identifier`` message for the create of a one-element sender-receiver interface."""
    data_elements = [{"name": element_name, "implementation_type": "float32"}]
    response = engine_refused(
        _engine_project(tmp_path), _interface(interface_name, kind="sender_receiver", data_elements=data_elements)
    )
    assert response["error"] == "invalid-identifier", response
    return response["message"]


def _assert_a_legal_suggestion(message: str) -> None:
    """The example name *message* offers is a legal Identifier, and no allowance is negative."""
    suggested = re.search(r"for example (?:to )?'([^']*)'", message)
    assert suggested is not None, message
    assert check_identifier(suggested.group(1)) is None, message
    assert "at most -" not in message


class TestTheFourGuardsAgreeAboutTheInitConstant:
    """``{Interface}_{Element}_Init`` is derived from **two** declared names, with a *joint* budget.

    ``_`` and ``_Init`` cost six of the 128, so the two names get 122 between them.
    Four guards agree about it — ``check_identifier_conformance`` reports,
    ``check_interface_names`` refuses at generation time, and the editing engine
    and ``write_element`` refuse before anything reaches disk — on the offending
    **pair** and the shared **reason** constant, never on a rendered sentence.
    """

    #: A pair whose two names sum to exactly the joint budget, so the constant is
    #: exactly ``MAX_IDENTIFIER_LENGTH`` characters — one more and every guard
    #: refuses.
    AT_THE_LIMIT = ("I" * 61, "E" * 61)
    #: The same pair one character over.
    OVER = ("I" * 62, "E" * 61)

    def test_a_pair_on_the_joint_budget_passes_all_four_guards(self, tmp_path: Path) -> None:
        interface_name, element_name = self.AT_THE_LIMIT
        assert len(interface_name) + len(element_name) == JOINT_BUDGET
        assert len(init_constant_name(interface_name, element_name)) == MAX_IDENTIFIER_LENGTH

        root = _interfaces_model(tmp_path, _valued_interface(interface_name, element_name, init=1.5))
        assert check_identifier_conformance(str(root)).issues == []
        generate_arxml(str(root), str(tmp_path / "ok.arxml"))

        written = _engine_project(tmp_path / "written")
        data_elements = [{"name": element_name, "implementation_type": "float32", "init": 1.5}]
        commit(written, _interface(interface_name, kind="sender_receiver", data_elements=data_elements))

        generic = _writable_root(tmp_path / "generic")
        write_element(
            str(generic),
            f"interfaces/{interface_name}.yaml",
            SRInterface(
                name=interface_name,
                kind="sender_receiver",
                data_elements=[{"name": element_name, "implementation_type": "float32", "init": 1.5}],
            ),
        )

    def test_one_character_over_is_reported_and_refused_by_all_four(self, tmp_path: Path) -> None:
        interface_name, element_name = self.OVER
        emitted = init_constant_name(interface_name, element_name)
        assert check_identifier(interface_name) is None and check_identifier(element_name) is None
        assert check_identifier(emitted) == REASON_LENGTH

        root = _interfaces_model(tmp_path, _valued_interface(interface_name, element_name, init=1.5))
        issues = check_identifier_conformance(str(root)).issues
        generation = refused(root, tmp_path / "out.arxml")

        written = _engine_project(tmp_path / "written")
        data_elements = [{"name": element_name, "implementation_type": "float32"}]
        engine = engine_refused(
            written, _interface(interface_name, kind="sender_receiver", data_elements=data_elements)
        )

        generic = _writable_root(tmp_path / "generic")
        element_writer = _refused_write(
            lambda: write_element(
                str(generic),
                f"interfaces/{interface_name}.yaml",
                SRInterface(
                    name=interface_name,
                    kind="sender_receiver",
                    data_elements=[{"name": element_name, "implementation_type": "float32"}],
                ),
            ),
            generic,
        )

        assert len(issues) == 1, issues
        assert engine["error"] == "invalid-identifier"
        assert engine["addresses"] == [_element_address("interfaces", interface_name)]
        for message in (issues[0], generation, engine["message"], element_writer):
            assert emitted in message, message
            assert f"'{interface_name}'" in message and f"'{element_name}'" in message, message
            assert REASON_LENGTH in message, message
            assert f"{JOINT_BUDGET} characters between them" in message, message

    def test_all_four_suggest_shortening_the_longer_name(self, tmp_path: Path) -> None:
        interface_name, element_name = "I" * 100, "E" * 30
        root = _interfaces_model(tmp_path, _valued_interface(interface_name, element_name))
        generic = _writable_root(tmp_path / "generic")

        messages = [
            check_identifier_conformance(str(root)).issues[0],
            refused(root, tmp_path / "out.arxml"),
            _refused_interface(tmp_path / "written", interface_name, element_name),
            _refused_write(
                lambda: write_element(
                    str(generic),
                    f"interfaces/{interface_name}.yaml",
                    SRInterface(
                        name=interface_name,
                        kind="sender_receiver",
                        data_elements=[{"name": element_name, "implementation_type": "float32"}],
                    ),
                ),
                generic,
            ),
        ]

        for message in messages:
            assert f"'{interface_name}' to at most 92 characters" in message, message

    def test_a_tie_suggests_the_data_element_everywhere(self, tmp_path: Path) -> None:
        """The name a designer changes with less blast radius."""
        interface_name, element_name = "I" * 62, "E" * 62
        root = _interfaces_model(tmp_path, _valued_interface(interface_name, element_name))

        report = check_identifier_conformance(str(root)).issues[0]
        generation = refused(root, tmp_path / "out.arxml")
        engine = _refused_interface(tmp_path / "written", interface_name, element_name)

        for message in (report, generation, engine):
            assert f"'{element_name}' to at most 60 characters" in message, message

    def test_the_write_path_clamps_the_suggestion(self, tmp_path: Path) -> None:
        """Two 125-character names overflow by 128, more than either is long: the suggestion is clamped.

        Unclamped, ``len(name) - overflow`` is negative and ``suggest_identifier``
        answers a name still over the limit instead of raising."""
        interface_name, element_name = "I" * 125, "E" * 125
        assert check_identifier(interface_name) is None and check_identifier(element_name) is None

        message = _refused_interface(tmp_path / "written", interface_name, element_name)

        _assert_a_legal_suggestion(message)

    def test_the_pair_is_checked_with_no_init_anywhere(self, tmp_path: Path) -> None:
        """The reservation is unconditional, like ``{enum}_CompuMethod``.

        A conditional rule would make the first ``init`` on one interface fail
        generation on a file nobody touched. The three application-type forms are
        conditional because the writer emits nothing for an undeclared field.
        """
        interface_name, element_name = self.OVER
        root = _interfaces_model(tmp_path, _valued_interface(interface_name, element_name))

        assert len(check_identifier_conformance(str(root)).issues) == 1
        assert init_constant_name(interface_name, element_name) in refused(root, tmp_path / "out.arxml")


class TestAnUnwritableInitValueIsRefusedBeforeItIsDumped:
    """An unwritable ``init`` is refused on the **write** path, before the model file's YAML dump.

    The change-set lifecycle materializes before pass D, so a value nothing can
    convert to decimal would reach ``yaml.safe_dump`` and raise CPython's own
    ``ValueError`` out of a well-formed request. The rule is a pass-D
    ``consistency-violation`` (``editing/diagnosis.py``), so the guard on the shared
    ``check_interface_init_constants`` refuses it first, for both write paths.

    The value is authored as hexadecimal on purpose: CPython bounds the decimal
    conversion and not ``int(s, 16)`` (``swcraft_tools.rendering``), so this is
    the one shape a hand-written model file can carry into the tool.
    """

    #: 5 000 hexadecimal digits — about 6 020 decimal ones, above the 4 300 a
    #: default interpreter will convert. Built with ``int(…, 16)``, the
    #: constructor the limit does not apply to, and spelled in a model file the
    #: same way, because ``yaml.safe_dump`` cannot write one.
    UNWRITABLE_HEX = "f" * 5000
    UNWRITABLE = int(UNWRITABLE_HEX, 16)
    #: The near miss: wide, and still convertible, so the refusal is about the
    #: limit rather than about the magnitude.
    WRITABLE = 10**4299

    #: A change set touching only the interface's ``description``, so the element is rewritten whole.
    _TOUCH_THE_DESCRIPTION = update("interfaces", "ISensor", [{"field": "description"}], "touched")

    def _seeded(self, tmp_path: Path, init_lines: str) -> Path:
        """A project whose ``ISensor`` carries *init_lines* as its one element's ``init``, written by hand.

        Hand-written, because the value is exactly the one ``yaml.safe_dump`` refuses: an authored ``0x…`` is
        how it reaches a project at all.
        """
        project = _engine_project(tmp_path)
        (project / "model" / "interfaces" / "ISensor.yaml").write_text(
            "name: ISensor\nkind: sender_receiver\ndata_elements:\n"
            f"  - name: value\n    implementation_type: float32\n    init:{init_lines}\n",
            encoding="utf-8",
            newline="\n",
        )
        return project

    def test_write_element_refuses_it(self, tmp_path: Path) -> None:
        root = _writable_root(tmp_path)

        message = _refused_write(
            lambda: write_element(
                str(root),
                "interfaces/ISensor.yaml",
                SRInterface(
                    name="ISensor",
                    kind="sender_receiver",
                    data_elements=[DataElement(name="value", implementation_type="float32", init=self.UNWRITABLE)],
                ),
            ),
            root,
        )

        assert "interface.init-unwritable-integer" in message

    def test_the_value_is_named_by_its_bit_length_never_by_its_digits(self, tmp_path: Path) -> None:
        """The value is named by its bit length.

        Counting the digits *is* the conversion that raises, so the message may not do it (``swcraft_tools.rendering``).
        """
        project = self._seeded(tmp_path, f" 0x{self.UNWRITABLE_HEX}")

        response = engine_refused(project, self._TOUCH_THE_DESCRIPTION)

        assert response["error"] == "consistency-violation"
        assert f"{self.UNWRITABLE.bit_length()} bits" in response["message"]

    def test_a_nested_value_is_found_and_located(self, tmp_path: Path) -> None:
        """``init`` is recursive, so the guard walks it — and says where."""
        project = self._seeded(tmp_path, f"\n      - a: 1\n        b: 0x{self.UNWRITABLE_HEX}")

        response = engine_refused(project, self._TOUCH_THE_DESCRIPTION)

        assert response["error"] == "consistency-violation"
        assert response["addresses"] == [_element_address("interfaces", "ISensor")]
        assert "init[0].b" in response["message"]

    def test_a_wide_but_convertible_value_passes_both_write_paths(self, tmp_path: Path) -> None:
        """Non-vacuity: 4 300 digits is the limit, and this is one under it."""
        written = _engine_project(tmp_path / "written")
        data_elements = [{"name": "value", "implementation_type": "float32", "init": self.WRITABLE}]
        commit(written, _interface("IWide", kind="sender_receiver", data_elements=data_elements))

        generic = _writable_root(tmp_path / "generic")
        write_element(
            str(generic),
            "interfaces/ISensor.yaml",
            SRInterface(
                name="ISensor",
                kind="sender_receiver",
                data_elements=[DataElement(name="value", implementation_type="uint32", init=self.WRITABLE)],
            ),
        )

    def test_the_write_path_and_check_model_refuse_it_under_the_same_rule(self, tmp_path: Path) -> None:
        """``check-model`` reports what the two write paths refuse, under one identifier."""
        root = _interfaces_model(tmp_path)
        # Hand-written, because the value is exactly the one `yaml.safe_dump`
        # refuses: an authored `0x…` is how it reaches a project at all.
        (root / "interfaces" / "ISensor.yaml").write_text(
            "name: ISensor\nkind: sender_receiver\ndata_elements:\n"
            f"  - name: value\n    implementation_type: float32\n    init: 0x{self.UNWRITABLE_HEX}\n",
            encoding="utf-8",
            newline="\n",
        )

        records = check_init_conformance(str(root)).records

        assert [record.rule for record in records] == ["interface.init-unwritable-integer"]


class TestBothCollisionHalvesAreRefused:
    """The derivation is **not injective**, so the constant collides two ways.

    Against an *interface* — a declared interface literally named ``{I}_{E}_Init``
    is a sibling of the constant in ``PortInterfaces`` — and against another
    *constant*: ``A_B``/``C`` and ``A``/``B_C`` both derive ``A_B_C_Init``.

    The three write-side guards raise :class:`ReservedNameError` with
    ``layer="interfaces"``, so the editing engine answers ``reserved_name_violation``
    rather than letting a ``ValueError`` escape. The report under a rule identifier
    is the validator's; this class is about the refusals.
    """

    @staticmethod
    def _sr(name: str, element_name: str) -> SRInterface:
        return SRInterface(
            name=name, kind="sender_receiver", data_elements=[{"name": element_name, "implementation_type": "float32"}]
        )

    def test_the_constant_collides_with_a_declared_interface_name(self, tmp_path: Path) -> None:
        colliding = init_constant_name("ISensor", "value")
        root = _interfaces_model(
            tmp_path,
            _valued_interface("ISensor", "value"),
            _valued_interface(colliding, "other"),
        )

        assert colliding in refused(root, tmp_path / "out.arxml")

    def test_the_engine_refuses_the_collision_in_both_directions(self, tmp_path: Path) -> None:
        """``ISensor`` is already held by the engine-built project, so forward creates the constant's name."""
        colliding = init_constant_name("ISensor", "value")
        forward = _engine_project(tmp_path / "forward")
        reverse = tmp_path / "reverse"
        commit_on_scaffold(reverse / "model", *float32_types(), sender_receiver(colliding, "other", "float32"))

        first = engine_refused(forward, sender_receiver(colliding, "other", "float32"))
        second = engine_refused(reverse, sender_receiver("ISensor", "value", "float32"))

        assert first["addresses"] == [_element_address("interfaces", colliding)]
        assert second["addresses"] == [_element_address("interfaces", "ISensor")]
        for response in (first, second):
            assert response["error"] == "consistency-violation"
            assert colliding in response["message"]

    @staticmethod
    def _sensor_root(tmp_path: Path) -> Path:
        """A model root holding ``ISensor``, its ``float32`` element type declared, through the engine."""
        root = _writable_root(tmp_path)
        return commit_on_scaffold(root, *float32_types(), sender_receiver("ISensor", "value", "float32"))

    def test_the_element_writer_refuses_the_collision(self, tmp_path: Path) -> None:
        colliding = init_constant_name("ISensor", "value")
        root = self._sensor_root(tmp_path)

        with pytest.raises(ReservedNameError) as raised:
            write_element(str(root), f"interfaces/{colliding}.yaml", self._sr(colliding, "other"))

        assert raised.value.layer == "interfaces"
        assert not (root / "interfaces" / f"{colliding}.yaml").exists()

    def test_the_underscore_ambiguity_is_refused_at_generation_time(self, tmp_path: Path) -> None:
        assert init_constant_name("A_B", "C") == init_constant_name("A", "B_C")
        root = _interfaces_model(tmp_path, _valued_interface("A_B", "C"), _valued_interface("A", "B_C"))

        message = refused(root, tmp_path / "out.arxml")

        assert init_constant_name("A_B", "C") in message
        assert "A_B" in message and "B_C" in message

    def test_the_underscore_ambiguity_is_refused_by_the_two_write_paths(self, tmp_path: Path) -> None:
        shared = init_constant_name("A_B", "C")

        written = _engine_project(tmp_path / "written")
        commit(written, sender_receiver("A_B", "C", "float32"))
        engine = engine_refused(written, sender_receiver("A", "B_C", "float32"))

        generic = _writable_root(tmp_path / "generic")
        commit_on_scaffold(generic, *float32_types(), sender_receiver("A_B", "C", "float32"))
        with pytest.raises(ReservedNameError) as element_writer:
            write_element(str(generic), "interfaces/A.yaml", self._sr("A", "B_C"))

        assert engine["error"] == "consistency-violation"
        assert engine["addresses"] == [_element_address("interfaces", "A")]
        assert shared in engine["message"]
        assert element_writer.value.layer == "interfaces"
        assert shared in str(element_writer.value)
        assert not (generic / "interfaces" / "A.yaml").exists()

    def test_rewriting_one_interface_in_place_is_not_a_collision_with_itself(self, tmp_path: Path) -> None:
        """Rewriting one interface in place is no collision with itself.

        ``write_element`` is also the *update* primitive: the interface already on disk under the same name is not a
        second claimant."""
        root = self._sensor_root(tmp_path)

        write_element(str(root), "interfaces/ISensor.yaml", self._sr("ISensor", "value"))

    def test_the_collision_holds_with_no_init_anywhere(self, tmp_path: Path) -> None:
        """Unconditional, like the length half: neither pair carries a value."""
        root = _interfaces_model(tmp_path, _valued_interface("A_B", "C"), _valued_interface("A", "B_C"))

        assert init_constant_name("A_B", "C") in refused(root, tmp_path / "out.arxml")


# ---------------------------------------------------------------------------
# The three access-point forms, and the four guards that must agree
# ---------------------------------------------------------------------------


def _access_component(
    port_name: str,
    member_name: str,
    *,
    list_name: str = "reads",
    swc_name: str = "A",
    interface_name: str = "IAcc",
) -> dict:
    """One component whose single runnable declares one access entry."""
    member_field = "operation" if list_name == "calls" else "element"
    return {
        "name": swc_name,
        "type": "application",
        "ports": [
            {
                "name": port_name,
                "direction": "provide" if list_name == "writes" else "require",
                "interface": interface_name,
            }
        ],
        "runnables": [{"name": "Run", list_name: [{"port": port_name, member_field: member_name}]}],
        "handle_termination_and_restart": "no_support",
    }


def _access_model(
    tmp_path: Path,
    port_name: str,
    member_name: str,
    *,
    list_name: str = "reads",
    interface_name: str = "IAcc",
) -> Path:
    """A model root whose one component reaches the access-point form once."""
    root = layered_model_root(tmp_path)
    seed_float32(root)
    interface = (
        {"name": interface_name, "kind": "client_server", "operations": [{"name": member_name, "arguments": []}]}
        if list_name == "calls"
        else {
            "name": interface_name,
            "kind": "sender_receiver",
            "data_elements": [{"name": member_name, "implementation_type": "float32"}],
        }
    )
    write_yaml(root / "interfaces" / f"{interface_name}.yaml", interface)
    seed_swc(root, _access_component(port_name, member_name, list_name=list_name, interface_name=interface_name))
    return root


def _access_pair(prefix: str, port_seed: str = "P", member_seed: str = "M", *, over: int = 0) -> tuple[str, str]:
    """A port name and a member name summing to the form's budget plus *over*."""
    budget = ACCESS_BUDGET[prefix] + over
    port_length = budget // 2
    return port_seed * port_length, member_seed * (budget - port_length)


def _swc_element(port_name: str, member_name: str, list_name: str = "reads") -> SWComponent:
    """The same component as :func:`_access_component`, as a model object."""
    return SWComponent.model_validate(_access_component(port_name, member_name, list_name=list_name))


def _access_operations(port_name: str, member_name: str, list_name: str = "reads") -> list[dict]:
    """The engine's path: the interface and the component of :func:`_access_model`, as one change set."""
    interface = (
        {"kind": "client_server", "operations": [{"name": member_name, "arguments": []}]}
        if list_name == "calls"
        else {"kind": "sender_receiver", "data_elements": [{"name": member_name, "implementation_type": "float32"}]}
    )
    component = {**_access_component(port_name, member_name, list_name=list_name), "group": "grp"}
    return [_interface("IAcc", **interface), create("swc", "A", component)]


def _refused_access(tmp_path: Path, port_name: str, member_name: str) -> str:
    """The engine's ``invalid-identifier`` message for :func:`_access_operations`' change set."""
    response = engine_refused(_engine_project(tmp_path), *_access_operations(port_name, member_name))
    assert response["error"] == "invalid-identifier", response
    return response["message"]


class TestTheFourGuardsAgreeAboutTheAccessPoints:
    """``R_{port}_{element}``, ``W_{port}_{element}`` and ``Call_{port}_{operation}`` have *joint* budgets.

    The prefix and the separating ``_`` cost three characters of the 128 for the
    two data forms and six for the call form, so the two declared names get
    **125** and **122** between them. Four guards agree about them —
    ``check_identifier_conformance`` reports, ``check_component_names`` refuses at
    generation time, and the editing engine and ``write_element`` refuse before
    anything reaches disk — on the offending **pair** and the shared **reason**
    constant, never on a rendered sentence. The two names are declared in
    **different layers** (port on the component, member on the interface), and the
    derived name is checked for every declared entry, whether or not it resolves.
    """

    @pytest.mark.parametrize("prefix", sorted(ACCESS_BUDGET), ids=repr)
    def test_a_pair_on_the_budget_passes_all_four_guards(self, prefix: str, tmp_path: Path) -> None:
        list_name = ACCESS_LIST_OF[prefix]
        port_name, member_name = _access_pair(prefix)
        assert len(port_name) + len(member_name) == ACCESS_BUDGET[prefix]
        assert len(access_point_name(prefix, port_name, member_name)) == MAX_IDENTIFIER_LENGTH

        root = _access_model(tmp_path, port_name, member_name, list_name=list_name)
        assert check_identifier_conformance(str(root)).issues == []
        generate_arxml(str(root), str(tmp_path / "ok.arxml"))

        written = _engine_project(tmp_path / "written")
        commit(written, *_access_operations(port_name, member_name, list_name))

        generic = _writable_root(tmp_path / "generic")
        write_element(str(generic), "swc/grp/A.yaml", _swc_element(port_name, member_name, list_name))

    @pytest.mark.parametrize("prefix", sorted(ACCESS_BUDGET), ids=repr)
    def test_one_character_over_is_reported_and_refused_by_all_four(self, prefix: str, tmp_path: Path) -> None:
        list_name = ACCESS_LIST_OF[prefix]
        port_name, member_name = _access_pair(prefix, over=1)
        emitted = access_point_name(prefix, port_name, member_name)
        assert check_identifier(port_name) is None and check_identifier(member_name) is None
        assert check_identifier(emitted) == REASON_LENGTH

        root = _access_model(tmp_path, port_name, member_name, list_name=list_name)
        issues = check_identifier_conformance(str(root)).issues
        generation = refused(root, tmp_path / "out.arxml")

        written = _engine_project(tmp_path / "written")
        engine = engine_refused(written, *_access_operations(port_name, member_name, list_name))

        generic = _writable_root(tmp_path / "generic")
        element_writer = _refused_write(
            lambda: write_element(str(generic), "swc/grp/A.yaml", _swc_element(port_name, member_name, list_name)),
            generic,
        )

        member_field = "operation" if list_name == "calls" else "element"
        entry = {"port": port_name, member_field: member_name}
        assert len(issues) == 1, issues
        assert engine["error"] == "invalid-identifier"
        assert engine["addresses"] == [
            _element_address(
                "swc", "A", {"field": "runnables"}, {"member": "Run"}, {"field": list_name}, {"member": entry}
            )
        ]
        for message in (issues[0], generation, engine["message"], element_writer):
            assert emitted in message, message
            assert f"'{port_name}'" in message and f"'{member_name}'" in message, message
            assert REASON_LENGTH in message, message
            assert f"{ACCESS_BUDGET[prefix]} characters between them" in message, message

    def test_all_four_suggest_shortening_the_longer_name(self, tmp_path: Path) -> None:
        port_name, member_name = "P" * 100, "M" * 30
        root = _access_model(tmp_path, port_name, member_name)
        generic = _writable_root(tmp_path / "generic")

        messages = [
            check_identifier_conformance(str(root)).issues[0],
            refused(root, tmp_path / "out.arxml"),
            _refused_access(tmp_path / "written", port_name, member_name),
            _refused_write(
                lambda: write_element(str(generic), "swc/grp/A.yaml", _swc_element(port_name, member_name)),
                generic,
            ),
        ]

        for message in messages:
            assert f"'{port_name}' to at most 95 characters" in message, message

    def test_a_tie_suggests_the_member_everywhere(self, tmp_path: Path) -> None:
        """The name a designer changes with less blast radius."""
        port_name, member_name = "P" * 63, "M" * 63
        root = _access_model(tmp_path, port_name, member_name)

        report = check_identifier_conformance(str(root)).issues[0]
        generation = refused(root, tmp_path / "out.arxml")
        engine = _refused_access(tmp_path / "written", port_name, member_name)

        for message in (report, generation, engine):
            assert f"'{member_name}' to at most 62 characters" in message, message

    def test_the_write_path_clamps_the_suggestion(self, tmp_path: Path) -> None:
        """Two 125-character names overflow by 125, more than either is long: the suggestion is clamped.

        Unclamped, ``len(name) - overflow`` is negative and ``suggest_identifier``
        answers a name still over the limit instead of raising."""
        port_name, member_name = "P" * 125, "M" * 125
        assert check_identifier(port_name) is None and check_identifier(member_name) is None

        message = _refused_access(tmp_path / "written", port_name, member_name)

        _assert_a_legal_suggestion(message)


class TestTheAccessPointUnderscoreAmbiguityIsRefused:
    """The derivation is **not injective**: ``a_b``/``c`` and ``a``/``b_c`` both derive ``R_a_b_c``.

    Two such entries under **one runnable** emit two elements under one
    ``SHORT-NAME``. The scope is the runnable, not the component: the four access
    containers are not path segments, so every access point of one runnable is a
    ``SHORT-NAME`` sibling of every other (``ShortNameScope``'s class docstring).

    The two write-side guards raise :class:`ReservedNameError` with
    ``layer="swc"``, so the editing engine answers ``consistency-violation``
    rather than letting a ``ValueError`` escape a well-formed change set. The
    report under a rule identifier is the validator's; this class is about the
    refusals.
    """

    #: Two entries of one runnable deriving one name, and the interface that
    #: declares both members so the model is otherwise resolvable.
    PAIRS = (("a_b", "c"), ("a", "b_c"))

    @classmethod
    def _component(cls) -> dict:
        return {
            "name": "A",
            "type": "application",
            "ports": [{"name": port, "direction": "require", "interface": "IAmb"} for port, _member in cls.PAIRS],
            "runnables": [{"name": "Run", "reads": [{"port": port, "element": member} for port, member in cls.PAIRS]}],
            "handle_termination_and_restart": "no_support",
        }

    def _model(self, tmp_path: Path) -> Path:
        root = layered_model_root(tmp_path)
        seed_float32(root)
        write_yaml(
            root / "interfaces" / "IAmb.yaml",
            {
                "name": "IAmb",
                "kind": "sender_receiver",
                "data_elements": [
                    {"name": "c", "implementation_type": "float32"},
                    {"name": "b_c", "implementation_type": "float32"},
                ],
            },
        )
        seed_swc(root, self._component())
        return root

    def test_the_two_entries_really_derive_one_name(self) -> None:
        assert access_point_name(READ_ACCESS_PREFIX, "a_b", "c") == access_point_name(READ_ACCESS_PREFIX, "a", "b_c")

    def test_it_is_refused_at_generation_time(self, tmp_path: Path) -> None:
        shared = access_point_name(READ_ACCESS_PREFIX, "a_b", "c")

        message = refused(self._model(tmp_path), tmp_path / "out.arxml")

        assert shared in message
        assert "'a_b'" in message and "'b_c'" in message

    def test_it_is_refused_by_the_two_write_paths(self, tmp_path: Path) -> None:
        shared = access_point_name(READ_ACCESS_PREFIX, "a_b", "c")
        data_elements = [
            {"name": "c", "implementation_type": "float32"},
            {"name": "b_c", "implementation_type": "float32"},
        ]

        written = _engine_project(tmp_path / "written")
        engine = engine_refused(
            written,
            _interface("IAmb", kind="sender_receiver", data_elements=data_elements),
            create("swc", "A", {**self._component(), "group": "grp"}),
        )

        generic = _writable_root(tmp_path / "generic")
        with pytest.raises(ReservedNameError) as element_writer:
            write_element(str(generic), "swc/grp/A.yaml", SWComponent.model_validate(self._component()))

        assert engine["error"] == "consistency-violation"
        assert engine["addresses"] == [_element_address("swc", "A")]
        assert shared in engine["message"]
        assert element_writer.value.layer == "swc"
        assert shared in str(element_writer.value)
        assert not (generic / "swc" / "grp" / "A.yaml").exists()

    def test_the_same_pair_in_two_runnables_is_not_a_collision(self, tmp_path: Path) -> None:
        """The scope is one runnable.

        Two runnables of one component each own their own ``RUNNABLE-ENTITY`` path segment, so two access points of one
        name under different runnables are not siblings."""
        root = layered_model_root(tmp_path)
        seed_float32(root)
        write_yaml(
            root / "interfaces" / "IAmb.yaml",
            {
                "name": "IAmb",
                "kind": "sender_receiver",
                "data_elements": [{"name": "c", "implementation_type": "float32"}],
            },
        )
        seed_swc(
            root,
            {
                "name": "A",
                "type": "application",
                "ports": [{"name": "a_b", "direction": "require", "interface": "IAmb"}],
                "runnables": [
                    {"name": "One", "reads": [{"port": "a_b", "element": "c"}]},
                    {"name": "Two", "reads": [{"port": "a_b", "element": "c"}]},
                ],
                "handle_termination_and_restart": "no_support",
            },
        )

        assert Path(generate_arxml(str(root), str(tmp_path / "out.arxml"))).exists()


# ---------------------------------------------------------------------------
# The eighth form on the three name-minting policies
#
# Any writer-reserved name is checked against every minting policy SWCraft owns,
# and there are three — `arxml_import/registry.py`'s `_reserve()` (phase A, pinned
# by `test_reserved_name_policies.py`'s `TestTheImporterCannotMintAReservedName`), `arxml_import/reconcile.py`
# (phase B, below) and `component_exchange/name_policies.py`'s two guards (in
# `test_component_import_names.py`, where the component path lives).
# ---------------------------------------------------------------------------

MINIMAL_SWC_FIXTURE = Path(__file__).parent / "fixtures" / "arxml" / "minimal_swc.arxml"


def _sr(name: str, element_name: str, type_name: str = "uint8") -> SRInterface:
    """One sender-receiver interface with one data element, as a model object."""
    return SRInterface(
        name=name, kind="sender_receiver", data_elements=[DataElement(name=element_name, implementation_type=type_name)]
    )


def _cs(name: str) -> CSInterface:
    return CSInterface(
        name=name,
        kind="client_server",
        operations=[
            CSOperation(name="Op", arguments=[CSArgument(name="a", direction="in", implementation_type="uint8")])
        ],
    )


def _swc_using(name: str, *interface_names: str) -> ImportedSwc:
    """An imported SWC with one require port per named interface."""
    return ImportedSwc(
        swc=SWComponent(
            name=name,
            type="application",
            ports=[
                Port(name=f"r{index}", direction="require", interface=interface)
                for index, interface in enumerate(interface_names)
            ],
        ),
        group="Components",
        path=f"/Pkg/{name}",
    )


def _second_sr_interface(interface_name: str, element_name: str) -> str:
    """The XML of one more SENDER-RECEIVER-INTERFACE for `minimal_swc.arxml`."""
    return (
        "                <SENDER-RECEIVER-INTERFACE>\n"
        f"                  <SHORT-NAME>{interface_name}</SHORT-NAME>\n"
        "                  <IS-SERVICE>false</IS-SERVICE>\n"
        "                  <DATA-ELEMENTS>\n"
        "                    <VARIABLE-DATA-PROTOTYPE>\n"
        f"                      <SHORT-NAME>{element_name}</SHORT-NAME>\n"
        '                      <TYPE-TREF DEST="IMPLEMENTATION-DATA-TYPE">'
        "/Acme/Chassis/DataTypes/WheelSpeedValue_impl</TYPE-TREF>\n"
        "                    </VARIABLE-DATA-PROTOTYPE>\n"
        "                  </DATA-ELEMENTS>\n"
        "                </SENDER-RECEIVER-INTERFACE>\n"
    )


def _export_with_a_second_interface(
    tmp_path: Path, interface_name: str, element_name: str, *, rename: dict[str, str] | None = None
) -> Path:
    """`minimal_swc.arxml` plus one more SR interface, required by one more port.

    SWCraft's writer refuses the shapes this section needs, so the interface is
    spliced in as text, with a port beside it so a rename has a *reference* to follow.
    """
    text = MINIMAL_SWC_FIXTURE.read_text(encoding="utf-8")
    for old, new in (rename or {}).items():
        text = text.replace(old, new)
    port = (
        "                    <R-PORT-PROTOTYPE>\n"
        f"                      <SHORT-NAME>rSecond</SHORT-NAME>\n"
        '                      <REQUIRED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">'
        f"/Acme/Chassis/Interfaces/{interface_name}</REQUIRED-INTERFACE-TREF>\n"
        "                    </R-PORT-PROTOTYPE>\n"
    )
    closing = "                </SENDER-RECEIVER-INTERFACE>\n"
    assert text.count(closing) == 1, "the fixture must declare exactly one SR interface"
    text = text.replace(closing, closing + _second_sr_interface(interface_name, element_name), 1)
    port_closing = "                    </R-PORT-PROTOTYPE>\n"
    text = text.replace(port_closing, port_closing + port, 1)
    # The behaviour states NO-SUPPORT: a component without a termination value is
    # refused, and `minimal_swc.arxml` is shared with the behaviour-loss suites.
    events_closing = "                      </EVENTS>\n"
    assert text.count(events_closing) == 1, "the fixture's behaviour must declare exactly one EVENTS list"
    text = text.replace(
        events_closing,
        events_closing
        + "                      <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>\n",
        1,
    )
    source = tmp_path / "with_second_interface.arxml"
    source.write_text(text, encoding="utf-8", newline="\n")
    return source


class TestPhaseBReconcilesTheInitConstantAgainstInterfaceNames:
    """Phase B learns the eighth form, and only the half it *can* repair.

    An interface literally named ``{I}_{E}_Init`` beside the pair ``(I, E)`` is a
    sibling of the constant in ``PortInterfaces``; it has a derived side to move,
    so it is renamed and reported. The **constant↔constant** half has nothing to
    rename: all four declared names are legal and referenced, so such an export
    imports unrenamed and the writer refuses the project — the documented residual
    ``identifier_violations``' docstring names.
    """

    def test_a_declared_interface_named_like_a_pair_constant_moves(self) -> None:
        colliding = init_constant_name("ISensor", "value")

        _registry, reconciled = reconcile_elements(interfaces=[_sr("ISensor", "value"), _sr(colliding, "other")])

        names = {iface.name for iface in reconciled.interfaces}
        assert names == {"ISensor", f"{colliding}{RENAME_SUFFIX}"}, names

    def test_the_reservation_reads_the_writers_own_derivation(self) -> None:
        """The reservation reads the writer's own derivation, not a restated ``_Init`` suffix rule.

        An interface merely *ending* in ``_Init`` collides with nothing unless some declared pair derives it."""
        assert reserved_interface_names([_sr("ISensor", "value"), _sr("Unrelated_Init", "other")]) == {}

        reserved = reserved_interface_names([_sr("ISensor", "value"), _sr(init_constant_name("ISensor", "value"), "o")])

        assert list(reserved) == [init_constant_name("ISensor", "value")]
        assert "ISensor" in reserved[init_constant_name("ISensor", "value")]
        assert "value" in reserved[init_constant_name("ISensor", "value")]

    def test_a_client_server_interface_named_like_a_constant_moves_too(self) -> None:
        """A CS interface derives no constant and is still a *sibling* of one."""
        colliding = init_constant_name("ISensor", "value")

        _registry, reconciled = reconcile_elements(interfaces=[_sr("ISensor", "value"), _cs(colliding)])

        assert {iface.name for iface in reconciled.interfaces} == {"ISensor", f"{colliding}{RENAME_SUFFIX}"}

    def test_a_port_reference_follows_the_renamed_interface(self) -> None:
        colliding = init_constant_name("ISensor", "value")
        swc = _swc_using("Consumer", colliding, "ISensor")

        _registry, reconciled = reconcile_elements(
            interfaces=[_sr("ISensor", "value"), _sr(colliding, "other")], swcs=[swc]
        )

        ports = {port.name: port.interface for port in reconciled.swcs[0].swc.ports}
        assert ports == {"r0": f"{colliding}{RENAME_SUFFIX}", "r1": "ISensor"}

    def test_an_untouched_swc_is_returned_as_is(self) -> None:
        swc = _swc_using("Consumer", "ISensor")

        _registry, reconciled = reconcile_elements(interfaces=[_sr("ISensor", "value")], swcs=[swc])

        assert reconciled.swcs[0] is swc

    def test_the_rename_is_recorded_with_its_reason(self) -> None:
        """The registry's record; `test_arxml_import_report.py` pins the report line through `run_import`."""
        colliding = init_constant_name("ISensor", "value")

        registry, _reconciled = reconcile_elements(interfaces=[_sr("ISensor", "value"), _sr(colliding, "other")])

        assert any(f"{colliding} -> {colliding}{RENAME_SUFFIX}" in line for line in registry.renames), registry.renames
        assert any("CONSTANT-SPECIFICATION" in line for line in registry.renames), registry.renames

    def test_a_renamed_interface_is_reported_under_the_name_the_export_declared(self) -> None:
        """The third ``*_source_names`` map: an over-length, colliding interface is reported as declared.

        The rename caps it at 128 characters, so without the map it would be
        reported under a string the export never contained.
        """
        declared = "I" * 60 + "_" + "E" * 68 + "_Init"
        assert check_identifier(declared) == REASON_LENGTH
        assert declared == init_constant_name("I" * 60, "E" * 68)

        _registry, reconciled = reconcile_elements(interfaces=[_sr("I" * 60, "E" * 68), _sr(declared, "other")])

        violations = identifier_violations(reconciled, [])

        assert violations, reconciled.interface_source_names
        assert any(declared in line and REASON_LENGTH in line for line in violations), violations

    def test_a_conforming_interface_set_is_returned_untouched(self) -> None:
        interfaces = [_sr("ISensor", "value"), _cs("ICalib")]

        _registry, reconciled = reconcile_elements(interfaces=interfaces)

        assert reconciled.interfaces is interfaces
        assert reconciled.interface_source_names == {}

    def test_the_interface_half_has_the_same_fixed_point_bound(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(reconcile, "_MAX_PASSES", 0)

        with pytest.raises(NameCollisionError, match="did not settle"):
            reconcile_elements(
                interfaces=[_sr("ISensor", "value"), _sr(init_constant_name("ISensor", "value"), "other")]
            )

    def test_the_underscore_ambiguity_has_nothing_to_rename(self) -> None:
        """Both declared names are legal on both pairs, so phase B leaves them."""
        assert init_constant_name("A_B", "C") == init_constant_name("A", "B_C")
        interfaces = [_sr("A_B", "C"), _sr("A", "B_C")]

        _registry, reconciled = reconcile_elements(interfaces=interfaces)

        assert reconciled.interfaces is interfaces
        assert identifier_violations(reconciled, []) == []


class TestAnImportCarryingTheConstantCollision:
    """A real ``run_import()`` into a project, handed back to ``check-model`` and the writer.

    That is the only oracle for "did the import produce something buildable". A buildable import runs
    into an empty project and gains the scaffold afterwards; an import broken on purpose runs onto the
    scaffold, because the engine refuses every change set on the broken model it leaves.
    """

    @staticmethod
    def _imported(tmp_path: Path, source: Path) -> Path:
        # The model is broken on purpose, so the engine cannot add the root's members after the import:
        # they are written by hand, as a modeller would, so what is checked is the imported content.
        model_root, _report = import_onto_the_scaffold(tmp_path, source)
        write_root_composition(model_root, sorted(swc.name for swc in read_swc_model(str(model_root))))
        return model_root

    @staticmethod
    def _imported_through_the_engine(tmp_path: Path, source: Path) -> Path:
        """As :meth:`_imported`, the processor, the root and its members committed through the engine."""
        model_root, _report = import_into_fresh_project(tmp_path, source)
        project = commit_on_scaffold(model_root).parent
        commit(project, *(root_member(name) for name in sorted(swc.name for swc in read_swc_model(str(model_root)))))
        return model_root

    def test_the_colliding_interface_is_renamed_and_the_project_builds(self, tmp_path: Path) -> None:
        colliding = init_constant_name("IWheelSpeed", "speedValue")
        source = _export_with_a_second_interface(tmp_path, colliding, "other")

        model_root = self._imported_through_the_engine(tmp_path, source)

        names = {path.stem for path in (model_root / "interfaces").glob("*.yaml")}
        assert names == {"IWheelSpeed", f"{colliding}{RENAME_SUFFIX}"}, names
        assert check_cross_layer_consistency(str(model_root)).issues == []
        generate_arxml(str(model_root), str(tmp_path / "out.arxml"))

    def test_the_port_written_to_disk_names_the_renamed_interface(self, tmp_path: Path) -> None:
        colliding = init_constant_name("IWheelSpeed", "speedValue")
        source = _export_with_a_second_interface(tmp_path, colliding, "other")

        model_root = self._imported_through_the_engine(tmp_path, source)

        swc = yaml.safe_load(next((model_root / "swc").rglob("WheelSpeedSensorSwc.yaml")).read_text(encoding="utf-8"))
        assert {port["interface"] for port in swc["ports"]} == {"IWheelSpeed", f"{colliding}{RENAME_SUFFIX}"}

    def test_the_underscore_ambiguity_imports_with_nothing_renamed(self, tmp_path: Path) -> None:
        source = _export_with_a_second_interface(
            tmp_path, "IWheelSpeed", "speed_Value", rename={"IWheelSpeed": "IWheelSpeed_speed", "speedValue": "Value"}
        )

        model_root, report = import_into_fresh_project(tmp_path, source)

        assert report.rename_lines == [], report.rename_lines
        assert {path.stem for path in (model_root / "interfaces").glob("*.yaml")} == {
            "IWheelSpeed_speed",
            "IWheelSpeed",
        }

    def test_the_writer_refuses_the_imported_underscore_ambiguity(self, tmp_path: Path) -> None:
        """Phase B has nothing to rename, so the writer refuses the project it wrote."""
        source = _export_with_a_second_interface(
            tmp_path, "IWheelSpeed", "speed_Value", rename={"IWheelSpeed": "IWheelSpeed_speed", "speedValue": "Value"}
        )
        model_root = self._imported(tmp_path, source)
        shared = init_constant_name("IWheelSpeed_speed", "Value")
        assert shared == init_constant_name("IWheelSpeed", "speed_Value")

        with pytest.raises(ValueError, match="CONSTANT-SPECIFICATION") as raised:
            generate_arxml(str(model_root), str(tmp_path / "never-written.arxml"))

        assert shared in str(raised.value)
        assert not (tmp_path / "never-written.arxml").exists()

    def test_check_model_reports_the_imported_underscore_ambiguity(self, tmp_path: Path) -> None:
        """``check-model`` reports the project the case above imports, as the writer refuses it.

        Weakening this to what the validator says would hide a disagreement between
        the two surfaces.
        """
        source = _export_with_a_second_interface(
            tmp_path, "IWheelSpeed", "speed_Value", rename={"IWheelSpeed": "IWheelSpeed_speed", "speedValue": "Value"}
        )
        model_root = self._imported(tmp_path, source)
        shared = init_constant_name("IWheelSpeed_speed", "Value")

        issues = check_cross_layer_consistency(str(model_root)).issues

        assert any(shared in issue for issue in issues), issues


# ---------------------------------------------------------------------------
# The three access-point forms on the three name-minting policies
#
# The same sweep the eighth form took: `arxml_import/registry.py`'s `_reserve()`
# (phase A, below), `reconcile.py` (phase B, below) and
# `component_exchange/name_policies.py`'s guards (in `test_component_import_names.py`).
# Both conclusions are *negative* — phase A cannot mint one of these names and
# phase B has nothing to reserve for one — so they are pinned as claims.
# ---------------------------------------------------------------------------


def _access_imported_swc(port_name: str, member_name: str, *, name: str = "Consumer") -> ImportedSwc:
    """An imported SWC whose one runnable writes one `(port, element)` pair."""
    return ImportedSwc(
        swc=SWComponent(
            name=name,
            type="application",
            ports=[Port(name=port_name, direction="provide", interface="IAcc")],
            runnables=[Runnable(name="Run", writes=[{"port": port_name, "element": member_name}])],
        ),
        group="Components",
        path=f"/Pkg/{name}",
    )


class TestNoAccessPointFormIsMintableByPhaseA:
    """The three access-point forms are unmintable by ``_reserve()``, for two independent reasons.

    * **Shape.** Every candidate keeps the declared name's first characters and
      *appends* only ``[a-z0-9_]``; an access point's name is a **prefixed** form,
      and each prefix carries a capital.
    * **Namespace.** Phase A mints the bare name of a package-level *element*; an
      access point is a grandchild of a runnable, two levels below any element the
      registry sees.
    """

    @pytest.mark.parametrize("prefix", sorted(ACCESS_BUDGET), ids=repr)
    def test_each_prefix_carries_a_capital_no_mint_can_produce(self, prefix: str) -> None:
        assert prefix.lower() != prefix, (
            f"the access-point prefix {prefix!r} must contain a capital: a fully lowercase prefix "
            "could be reached by _reserve()'s '_app_{lower_snake_package}' and '_{k}_app' forms"
        )

    def test_every_candidate_only_appends_and_never_prepends(self) -> None:
        """Taken from the generator, so a fourth candidate shape has to come through this assertion."""
        registry = PathRegistry()
        registry.register("/P/A/Level", "Level", "application_types")
        candidates = list(islice(registry._collision_candidates("Level", "/P/B/Level"), 8))

        for minted in candidates:
            assert minted.startswith("Level"), minted
            assert re.fullmatch(r"[a-z0-9_]*", minted[len("Level") :]), minted
            for prefix in ACCESS_BUDGET:
                assert not minted.startswith(prefix), minted

    def test_a_real_import_carrying_access_points_mints_nothing(self, tmp_path: Path) -> None:
        """An export whose runnable declares an access point imports with an empty rename list."""
        source = _export_with_a_send_point(tmp_path, "pWheelSpeed", "speedValue")

        model_root, report = import_into_fresh_project(tmp_path, source)

        assert report.rename_lines == [], report.rename_lines
        swc = yaml.safe_load(next((model_root / "swc").rglob("WheelSpeedSensorSwc.yaml")).read_text(encoding="utf-8"))
        assert without_uuids(swc["runnables"][0]["writes"]) == [{"port": "pWheelSpeed", "element": "speedValue"}]


class TestNoOperationEventFormIsMintableByPhaseA:
    """``OIT_{port}_{operation}`` checked against the minting policies, for the same two reasons.

    * **Shape.** ``OIT_`` is a prefix carrying capitals, and every candidate
      ``_reserve()`` mints keeps the declared name's first characters and only
      appends ``[a-z0-9_]``, so no mint can produce it.
    * **Namespace.** An ``OPERATION-INVOKED-EVENT`` sits below a component's
      ``SWC-INTERNAL-BEHAVIOR``, no package-level element, and its one clash (two
      pairs deriving one base) is numbered by the writer's event counter, so there
      is nothing to reserve and nothing to rename.

    **What this does not reach:** the two refusing policies are not asked here.
    ``component_exchange/name_policies.illegal_identifiers`` checks the pair shape
    through the writer's own ``_event_base_name`` and ``_unique_event_names``
    (``test_operation_event_exchange.py``), and ``writer/write_checks`` gains no
    reserved component name with this form.
    """

    def test_the_prefix_carries_a_capital_no_mint_can_produce(self) -> None:
        assert OPERATION_EVENT_PREFIX.lower() != OPERATION_EVENT_PREFIX, (
            f"the operation-event prefix {OPERATION_EVENT_PREFIX!r} must contain a capital: a fully lowercase "
            "prefix could be reached by _reserve()'s '_app_{lower_snake_package}' and '_{k}_app' forms"
        )

    def test_no_candidate_starts_with_the_prefix(self) -> None:
        """Taken from the generator, as the access-point case is."""
        registry = PathRegistry()
        registry.register("/P/A/Level", "Level", "application_types")
        candidates = list(islice(registry._collision_candidates("Level", "/P/B/Level"), 8))

        for minted in candidates:
            assert minted.startswith("Level"), minted
            assert not minted.startswith(OPERATION_EVENT_PREFIX), minted


class TestPhaseBHasNothingToReserveForAnAccessPoint:
    """Phase B has nothing to reserve for the three access-point forms.

    An access point is not a package-level element, and its one clash — with
    another entry of its own runnable — has no derived side to move. The length
    half is asymmetric on purpose: :func:`identifier_violations` checks *declared*
    names, so an export whose derived access point overflows **imports**, and
    ``check-model`` and the writer refuse the project it wrote — the documented
    residual every generated form has.
    """

    def test_a_reconcile_pass_leaves_an_access_carrying_swc_untouched(self) -> None:
        swc = _access_imported_swc("pSpeed", "speed")

        registry, reconciled = reconcile_elements(interfaces=[_sr("IAcc", "speed")], swcs=[swc])

        assert reconciled.swcs[0] is swc
        assert registry.renames == [], registry.renames
        assert reconciled.swc_source_names == {}

    def test_an_interface_named_like_an_access_point_is_not_reserved(self) -> None:
        """An interface may be named ``W_pSpeed_speed`` beside the pair.

        The constant is a *sibling* of the interfaces and an access point is not."""
        colliding = access_point_name(WRITE_ACCESS_PREFIX, "pSpeed", "speed")
        interfaces = [_sr("IAcc", "speed"), _sr(colliding, "other")]

        _registry, reconciled = reconcile_elements(
            interfaces=interfaces, swcs=[_access_imported_swc("pSpeed", "speed")]
        )

        assert reconciled.interfaces is interfaces
        assert {iface.name for iface in reconciled.interfaces} == {"IAcc", colliding}

    def test_an_over_budget_pair_is_a_residual_and_not_a_violation(self) -> None:
        port_name, member_name = _access_pair(WRITE_ACCESS_PREFIX, over=1)
        assert check_identifier(port_name) is None and check_identifier(member_name) is None
        assert check_identifier(access_point_name(WRITE_ACCESS_PREFIX, port_name, member_name)) == REASON_LENGTH

        _registry, reconciled = reconcile_elements(
            interfaces=[_sr("IAcc", member_name)], swcs=[_access_imported_swc(port_name, member_name)]
        )

        assert identifier_violations(reconciled, []) == []


def _export_with_a_send_point(tmp_path: Path, port: str, element: str) -> Path:
    """``minimal_swc.arxml`` with a renamed port and element and one ``DATA-SEND-POINTS`` access.

    Its provide port and data element are renamed to *port* and *element*, and the access is spliced into its one
    runnable.

    Spliced as text because the writer refuses to emit these shapes. The access's
    ``SHORT-NAME`` is the derived name: the importer states a source name only
    where it differs, so the model keeps the derived name this section judges.
    """
    text = MINIMAL_SWC_FIXTURE.read_text(encoding="utf-8")
    text = text.replace("pWheelSpeed", port).replace("speedValue", element)
    derived = access_point_name(WRITE_ACCESS_PREFIX, port, element)
    access = (
        "                          <DATA-SEND-POINTS>\n"
        "                            <VARIABLE-ACCESS>\n"
        f"                              <SHORT-NAME>{derived}</SHORT-NAME>\n"
        "                              <ACCESSED-VARIABLE>\n"
        "                                <AUTOSAR-VARIABLE-IREF>\n"
        '                                  <PORT-PROTOTYPE-REF DEST="P-PORT-PROTOTYPE">'
        f"/Acme/Chassis/Components/WheelSpeedSensorSwc/{port}</PORT-PROTOTYPE-REF>\n"
        '                                  <TARGET-DATA-PROTOTYPE-REF DEST="VARIABLE-DATA-PROTOTYPE">'
        f"/Acme/Chassis/Interfaces/IWheelSpeed/{element}</TARGET-DATA-PROTOTYPE-REF>\n"
        "                                </AUTOSAR-VARIABLE-IREF>\n"
        "                              </ACCESSED-VARIABLE>\n"
        "                            </VARIABLE-ACCESS>\n"
        "                          </DATA-SEND-POINTS>\n"
    )
    anchor = "                          <SYMBOL>WheelSpeedSensorRun</SYMBOL>\n"
    assert text.count(anchor) == 1, "the fixture must declare exactly one runnable"
    text = text.replace(anchor, access + anchor)
    source = tmp_path / "with_send_point.arxml"
    source.write_text(text, encoding="utf-8", newline="\n")
    return source


class TestAnImportCarryingAnOverBudgetAccessPair:
    """The residual, end to end.

    ``run_import()`` succeeds and the project it writes is one ``check-model`` reports and the writer refuses.

    Imported with nothing renamed, reported, refused — "did the import produce
    something buildable" has no other oracle.
    """

    PORT, MEMBER = _access_pair(WRITE_ACCESS_PREFIX, over=1)

    @classmethod
    def _imported(cls, tmp_path: Path) -> Path:
        source = _export_with_a_send_point(tmp_path, cls.PORT, cls.MEMBER)
        # An ARXML export carries no processor, so the scaffold is committed before the import.
        model_root, report = import_onto_the_scaffold(tmp_path, source)
        assert report.rename_lines == [], report.rename_lines
        return model_root

    def test_the_pair_imports_with_nothing_renamed(self, tmp_path: Path) -> None:
        model_root = self._imported(tmp_path)

        swc = yaml.safe_load(next((model_root / "swc").rglob("WheelSpeedSensorSwc.yaml")).read_text(encoding="utf-8"))
        assert without_uuids(swc["runnables"][0]["writes"]) == [{"port": self.PORT, "element": self.MEMBER}]

    def test_check_model_reports_the_imported_pair(self, tmp_path: Path) -> None:
        model_root = self._imported(tmp_path)
        emitted = access_point_name(WRITE_ACCESS_PREFIX, self.PORT, self.MEMBER)

        issues = check_identifier_conformance(str(model_root)).issues

        assert any(emitted in issue and REASON_LENGTH in issue for issue in issues), issues

    def test_the_writer_refuses_the_imported_pair(self, tmp_path: Path) -> None:
        model_root = self._imported(tmp_path)
        emitted = access_point_name(WRITE_ACCESS_PREFIX, self.PORT, self.MEMBER)

        with pytest.raises(ValueError, match="access point") as raised:
            generate_arxml(str(model_root), str(tmp_path / "never-written.arxml"))

        assert emitted in str(raised.value)
        assert not (tmp_path / "never-written.arxml").exists()


# ---------------------------------------------------------------------------
# The case fold, held over the whole reserved set
# ---------------------------------------------------------------------------


def _generated_claim_case(suffix: str) -> tuple[str, list, list, list, dict]:
    """For *suffix*, a base the writer generates ``{base}{suffix}`` for, and a declared case-only spelling of it.

    Returns ``(claim, data_types, interfaces, swc names, application fields)``:
    the declared name that differs from the generated form only in case, and the
    declarations that make the writer generate the form. A data-type claim is an
    application type, of its owner's package: a form collides inside its owner's
    package only.
    """
    claim = f"base{suffix}".swapcase()
    if suffix == COMPU_METHOD_SUFFIX:
        return claim, [enum_data_type("Base"), application_data_type(claim)], [], [], {}
    if suffix in (IMPLEMENTATION_SUFFIX, TIMING_SUFFIX):
        return claim, [], [], ["Base", claim], {}
    if suffix == INIT_CONSTANT_SUFFIX:
        interfaces = [
            SRInterface(
                name="base", kind="sender_receiver", data_elements=[DataElement(name="x", implementation_type="t")]
            ),
            SRInterface(
                name="BASE_X_iNIT",
                kind="sender_receiver",
                data_elements=[DataElement(name="y", implementation_type="t")],
            ),
        ]
        return "BASE_X_iNIT", [], interfaces, [], {}
    field = {
        UNIT_SUFFIX: {"unit": "km/h"},
        COMPU_SUFFIX: {"conversion": {"factor": 2.0}},
        RANGE_SUFFIX: {"range": {"min": 0.0, "max": 1.0}},
    }[suffix]
    return claim, [application_data_type("Base", **field), application_data_type(claim)], [], [], field


class TestTheFoldIsHeldOverTheWholeReservedSet:
    """Every generated form's claim is compared ignoring case, at both gates.

    ``[constr_2508]`` makes a ``SHORT-NAME`` unique **ignoring case** within its
    package, and each of the seven forms is emitted beside the declared elements of
    its root package, so a case-only spelling is the same collision as the exact
    one: ``import model``'s phase B renames it and ``import component`` refuses it.

    Under the fold the suffixes' capital letters no longer keep the registry's
    lowercase mints off them: a ``{bare}_app_{lower_snake_package}`` mint *can*
    end in a folded suffix when the package is named like one. That name is then
    phase B's to rename, so the import still writes no project the writer refuses.
    """

    @pytest.mark.parametrize("suffix", WRITER_RESERVED_SUFFIXES, ids=repr)
    def test_phase_b_reserves_the_case_only_spelling(self, suffix: str) -> None:
        claim, data_types, interfaces, swcs, _field = _generated_claim_case(suffix)
        if data_types:
            assert claim in reserved_data_type_names({dt.name: dt for dt in data_types})
        if interfaces:
            assert set(reserved_interface_names(interfaces)) == {claim}
        if swcs:
            # "Base" emits both forms: the timing base set is the implementation one here.
            assert set(reserved_swc_names(set(swcs), {"Base"}, {"Base"})) == {claim}

    @pytest.mark.parametrize("suffix", WRITER_RESERVED_SUFFIXES, ids=repr)
    def test_import_component_refuses_the_case_only_spelling(self, suffix: str) -> None:
        from swcraft_tools.component_exchange.name_policies import reserved_name_violations

        claim, data_types, interfaces, swcs, _field = _generated_claim_case(suffix)
        # A budgeted incoming component, so it emits `Base_Timing` as well as `Base_Implementation`.
        budgeted = [Runnable(name="Run", wcet="1us", wcet_type="gross")]
        violations = reserved_name_violations(
            SWComponent(name="Base", runnables=budgeted) if swcs else SWComponent(name="Unrelated"),
            [dt for dt in data_types if dt.name == claim],
            {},
            {claim} if swcs else set(),
            {(data_type_layer(dt), dt.name): dt for dt in data_types if dt.name != claim},
            [iface for iface in interfaces if iface.name == claim],
            {iface.name: iface for iface in interfaces if iface.name != claim},
        )
        assert len(violations) == 1 and f"'{claim}'" in violations[0], violations

    @pytest.mark.parametrize("suffix", WRITER_RESERVED_SUFFIXES, ids=repr)
    def test_a_replacement_is_never_a_case_only_spelling_of_a_taken_name(self, suffix: str) -> None:
        taken = {f"x{suffix}_app".upper()}
        assert free_name(f"x{suffix}", taken).casefold() not in {name.casefold() for name in taken}


class TestTheElementsNamesAreJudgedToo:
    """``identifier_violations(reconciled, elements)`` judges each element's name.

    It judges each unit, compu method and data constraint name and each table entry's name."""

    def test_an_element_name_and_a_table_entry_name_are_judged(self) -> None:
        from swcraft_tools.schema import DataConstr, TableEntry, TextTable, Unit

        _registry, reconciled = reconcile_elements()
        elements = [
            Unit(name="Probe Unit", display_name="km/h"),
            TextTable(name="ProbeTable", kind="texttable", entries=[TableEntry(name="Probe Off", value=0)]),
            DataConstr(name="ProbeLimits"),
        ]

        assert identifier_violations(reconciled, elements) == [
            f"unit 'Probe Unit': {REASON_PATTERN}",
            f"compu method 'ProbeTable' entry 'Probe Off': {REASON_PATTERN}",
        ]

    def test_an_import_stating_one_is_aborted_with_nothing_written(self, tmp_path: Path) -> None:
        from test_data_description_import import _import, application, package, texttable

        with pytest.raises(ValueError, match="Import aborted with nothing written") as raised:
            _import(
                tmp_path,
                package(
                    "ProbeTypes",
                    texttable("ProbeTable", ((0, "Probe Off", ""), (1, "ProbeOn", "")))
                    + application("ProbeMode", compu="/ProbeTypes/ProbeTable"),
                ),
            )

        assert "compu method 'ProbeTable' entry 'Probe Off'" in str(raised.value)
        model_root = tmp_path / "proj" / "model"
        assert not list((model_root / "data_types").rglob("*.yaml"))
