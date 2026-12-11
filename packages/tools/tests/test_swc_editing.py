"""Components, their ports and the connectors between them, created through the editing engine.

A refusal is asserted as the engine answers it (``engine_refusal.refused``): the protocol code and the addresses it
names, the model root unchanged and one rejection record appended.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from engine_model import (
    application_component,
    commit,
    commit_on_scaffold,
    create,
    float32_types,
    root_member,
    sender_receiver,
    stored_document,
    stored_path,
)
from engine_refusal import fields_named, refused
from swcraft_tools.reader import read_connectors, read_swc_model

TERMINATION = "handle_termination_and_restart"


def _swc(name: str, **fields: Any) -> dict[str, Any]:
    return create("swc", name, application_component(name, **fields))


def _port(component: str, name: str, direction: str, interface: str) -> dict[str, Any]:
    value = {"name": name, "direction": direction, "interface": interface}
    return create("swc", component, value, [{"field": "ports"}, {"member": name}])


def _connector(name: str, source: tuple[str, str], target: tuple[str, str]) -> dict[str, Any]:
    value = {"name": name, "from": {"swc": source[0], "port": source[1]}, "to": {"swc": target[0], "port": target[1]}}
    return create("connectors", name, value)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """The ``float32`` type and the interfaces ``ISpeed`` and ``IBar``."""
    commit_on_scaffold(
        tmp_path / "model",
        *float32_types(),
        sender_receiver("ISpeed", "speed", "float32"),
        sender_receiver("IBar", "bar", "float32"),
    )
    return tmp_path


def _components(project: Path) -> dict[str, Any]:
    return {swc.name: swc for swc in read_swc_model(str(project / "model"))}


# ---------------------------------------------------------------------------
# A component
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("swc_type", ["application", "service"])
def test_a_component_is_stored_under_its_group_and_reads_back(project: Path, swc_type: str) -> None:
    commit(project, _swc("FooSWC", type=swc_type))

    assert stored_path(project, "swc", "FooSWC", group="body").is_file()
    assert _components(project)["FooSWC"].type == swc_type


def test_a_component_without_a_type_is_an_application(project: Path) -> None:
    commit(project, create("swc", "FooSWC", {"name": "FooSWC", "group": "body", TERMINATION: "no_support"}))

    assert _components(project)["FooSWC"].type == "application"


def test_a_name_the_layer_holds_is_refused(project: Path) -> None:
    commit(project, _swc("FooSWC"))

    response = refused(project, _swc("FooSWC"))

    assert response["error"] == "identity-conflict"
    assert response["addresses"] == [{"layer": "swc", "element": "FooSWC"}]


def test_an_empty_name_is_refused(project: Path) -> None:
    assert refused(project, _swc(""))["error"] == "schema-violation"


def test_a_type_outside_the_three_is_refused(project: Path) -> None:
    response = refused(project, _swc("FooSWC", type="bogus"))

    assert response["error"] == "schema-violation"
    assert response["addresses"] == [{"layer": "swc", "element": "FooSWC"}]


class TestTheReservedImplementationNames:
    """A name that would share a ``SHORT-NAME`` with a component's generated ``SWC-IMPLEMENTATION`` is refused."""

    @pytest.mark.parametrize(("held", "created"), [("Foo", "Foo_Implementation"), ("Foo_Implementation", "Foo")])
    def test_the_twin_is_refused_in_either_order(self, project: Path, held: str, created: str) -> None:
        commit(project, _swc(held))

        response = refused(project, _swc(created))

        assert response["error"] == "consistency-violation"
        assert response["addresses"] == [{"layer": "swc", "element": created}]

    @pytest.mark.parametrize(
        "names",
        [
            pytest.param(("Bar_Implementation",), id="implementation-suffix-with-no-twin"),
            pytest.param(("B", "B_InternalBehavior"), id="internal-behavior-twin"),
            pytest.param(("SwCraftComposition",), id="the-old-composition-name"),
        ],
    )
    def test_a_name_that_collides_with_nothing_is_committed(self, project: Path, names: tuple[str, ...]) -> None:
        commit(project, *(_swc(name) for name in names))

        assert set(_components(project)) == set(names)


class TestTheTerminationHandling:
    """The field is required and the engine chooses no value for it."""

    @pytest.mark.parametrize("value", ["no_support", "can_be_terminated", "can_be_terminated_and_restarted"])
    def test_a_value_is_written_and_reads_back(self, project: Path, value: str) -> None:
        commit(project, _swc("FooSWC", **{TERMINATION: value}))

        assert stored_document(project, "swc", "FooSWC", group="body")[TERMINATION] == value
        assert _components(project)["FooSWC"].handle_termination_and_restart == value

    def test_a_component_stating_none_is_refused(self, project: Path) -> None:
        value = {"name": "FooSWC", "type": "application", "group": "body"}

        response = refused(project, create("swc", "FooSWC", value))

        assert response["error"] == "consistency-violation"
        assert TERMINATION in response["message"]

    def test_a_value_outside_the_three_is_refused(self, project: Path) -> None:
        response = refused(project, _swc("FooSWC", **{TERMINATION: "restart"}))

        assert response["error"] == "schema-violation"
        assert not stored_path(project, "swc", "FooSWC", group="body").exists()


# ---------------------------------------------------------------------------
# A port
# ---------------------------------------------------------------------------


def test_ports_are_added_in_order_and_read_back(project: Path) -> None:
    commit(project, _swc("FooSWC"))

    commit(project, _port("FooSWC", "pOut", "provide", "ISpeed"), _port("FooSWC", "pIn", "require", "IBar"))

    ports = _components(project)["FooSWC"].ports
    assert [(port.name, port.direction, port.interface) for port in ports] == [
        ("pOut", "provide", "ISpeed"),
        ("pIn", "require", "IBar"),
    ]


def test_a_port_name_the_component_holds_is_refused(project: Path) -> None:
    commit(project, _swc("FooSWC"), _port("FooSWC", "pOut", "provide", "ISpeed"))

    response = refused(project, _port("FooSWC", "pOut", "provide", "ISpeed"))

    assert response["error"] == "identity-conflict"


def test_a_port_direction_outside_the_two_is_refused(project: Path) -> None:
    commit(project, _swc("FooSWC"))

    assert refused(project, _port("FooSWC", "pX", "invalid", "ISpeed"))["error"] == "schema-violation"


def test_a_port_of_an_absent_component_is_a_broken_reference(project: Path) -> None:
    operation = _port("NonExistent", "pX", "provide", "ISpeed")

    response = refused(project, operation)

    assert response["error"] == "broken-reference"
    assert response["addresses"] == [operation["address"]]


# ---------------------------------------------------------------------------
# A connector
# ---------------------------------------------------------------------------

PROVIDER = ("ProviderSWC", "pOut")
REQUIRER = ("RequirerSWC", "rIn")


def _connected(project: Path, provided: str = "ISpeed", required: str = "ISpeed") -> None:
    """Place a provider and a requirer on the root, the one port of each typed by *provided* and *required*."""
    commit(
        project,
        _swc("ProviderSWC", ports=[{"name": "pOut", "direction": "provide", "interface": provided}]),
        _swc(
            "RequirerSWC",
            ports=[
                {"name": "rIn", "direction": "require", "interface": required},
                {"name": "rOut", "direction": "require", "interface": "ISpeed"},
            ],
        ),
        root_member("ProviderSWC"),
        root_member("RequirerSWC"),
    )


def test_a_connector_is_stored_and_reads_back(project: Path) -> None:
    _connected(project)

    commit(project, _connector("Provider_to_Requirer", PROVIDER, REQUIRER))

    (connector,) = read_connectors(str(project / "model"))
    assert (connector.name, connector.from_.swc, connector.to.port) == ("Provider_to_Requirer", "ProviderSWC", "rIn")
    assert stored_path(project, "connectors", "Provider_to_Requirer").is_file()


def test_a_connector_name_the_layer_holds_is_refused(project: Path) -> None:
    _connected(project)
    commit(project, _connector("Provider_to_Requirer", PROVIDER, REQUIRER))

    assert refused(project, _connector("Provider_to_Requirer", PROVIDER, REQUIRER))["error"] == "identity-conflict"


def test_an_endpoint_naming_an_absent_component_is_a_broken_reference(project: Path) -> None:
    _connected(project)

    response = refused(project, _connector("Bad", ("MissingSWC", "pOut"), REQUIRER))

    assert response["error"] == "broken-reference"
    assert fields_named(response) == ["from", "swc"]
    assert "MissingSWC" in response["message"]


def test_a_source_that_is_no_provide_port_is_refused(project: Path) -> None:
    _connected(project)

    response = refused(project, _connector("Bad", ("RequirerSWC", "rOut"), REQUIRER))

    assert response["error"] == "consistency-violation"
    assert fields_named(response) == ["from", "port"]


def test_a_pair_whose_interfaces_do_not_match_is_refused_naming_the_element_with_no_counterpart(project: Path) -> None:
    _connected(project, provided="ISpeed", required="IBar")

    response = refused(project, _connector("Bad", PROVIDER, REQUIRER))

    assert response["error"] == "consistency-violation"
    assert {address["element"] for address in response["addresses"]} == {"Bad"}
    assert "'bar'" in response["message"]


class TestTheResolvedCompatibilityCondition:
    """Two interfaces of different names join when their elements' types resolve to one structure."""

    @staticmethod
    def _model(project: Path, required_element: str) -> None:
        base = {"name": "u8_base", "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8_t"}

        def _interface(name: str, type_name: str, *elements: str) -> dict[str, Any]:
            data_elements = [{"name": element, "implementation_type": type_name} for element in elements]
            return create("interfaces", name, {"name": name, "kind": "sender_receiver", "data_elements": data_elements})

        commit(
            project,
            create("base_types", "u8_base", base),
            *(
                create("implementation_types", name, {"name": name, "kind": "value_type", "base": "u8_base"})
                for name in ("Count", "Tally")
            ),
            _interface("IStatusWide", "Count", "speed", "level"),
            _interface("IStatusNarrow", "Tally", required_element),
        )
        _connected(project, provided="IStatusWide", required="IStatusNarrow")

    def test_a_pair_the_standard_joins_is_committed(self, project: Path) -> None:
        self._model(project, required_element="speed")

        commit(project, _connector("Status", PROVIDER, REQUIRER))

        assert [connector.name for connector in read_connectors(str(project / "model"))] == ["Status"]

    def test_a_pair_it_does_not_join_is_refused(self, project: Path) -> None:
        self._model(project, required_element="torque")

        response = refused(project, _connector("Status", PROVIDER, REQUIRER))

        assert response["error"] == "consistency-violation"
        assert read_connectors(str(project / "model")) == []


def test_an_undeclared_interface_is_the_ports_defect_and_not_the_connectors(project: Path) -> None:
    """The compatibility check abstains: only the port naming the undeclared interface is addressed."""
    commit(project, _swc("ProviderSWC"), _swc("RequirerSWC"), root_member("ProviderSWC"), root_member("RequirerSWC"))

    response = refused(
        project,
        _port("ProviderSWC", "pOut", "provide", "ISpeed"),
        _port("RequirerSWC", "rIn", "require", "IThrottle"),
        _connector("Abstained", PROVIDER, REQUIRER),
    )

    assert response["error"] == "broken-reference"
    assert {(address["layer"], address["element"]) for address in response["addresses"]} == {("swc", "RequirerSWC")}
