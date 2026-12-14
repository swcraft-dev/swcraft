"""Tests for resolve.reference_candidates: what the refusal of a dangling reference says beside the finding.

The nearest names by target shape, and the advice to give a name in the sibling field that takes it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import swcraft_tools.editing.address as address_mod
import swcraft_tools.editing.registry as reg
import swcraft_tools.editing.resolve as resolve_mod
from model_files import write_model_element
from repo_scripts import copy_agent_task_bench
from swcraft_tools.contract import load_contract
from swcraft_tools.editing.address import Address, FieldStep, MemberStep
from swcraft_tools.editing.diagnosis import RULE_CODES
from swcraft_tools.editing.engine import handle_request
from swcraft_tools.editing.protocol import REST_AS_HELD
from swcraft_tools.editing.resolve import ROLE_FIELD_LAYERS, ROLE_LAYERS, Role, reference_candidates


def _member(name: str, **facts: Any) -> SimpleNamespace:
    return SimpleNamespace(name=name, **facts)


#: A snapshot the resolver reads by layer name out of its ``state``: two components with a port
#: each, two compositions with a port each, two hardware elements of different kinds, requirements
#: whose ids hold a ``.``, and one type of each data-type layer spelled alike.
_SNAPSHOT = SimpleNamespace(
    state={
        "swc": [
            SimpleNamespace(name="Sensor", ports=[_member("pTemperature")], runnables=[_member("Sample")]),
            SimpleNamespace(name="Display", ports=[_member("rTemperature")], runnables=[_member("Show")]),
        ],
        "interfaces": [SimpleNamespace(name="ITemp", data_elements=[_member("value")], operations=[])],
        "compositions": [
            SimpleNamespace(name="Cluster", ports=[_member("rTemperatureIn")], members=[], delegations=[]),
            SimpleNamespace(name="Body", ports=[_member("rTemperatures")], members=[], delegations=[]),
        ],
        "hardware": [SimpleNamespace(name="Core0", kind="core"), SimpleNamespace(name="Core1x", kind="partition")],
        "requirements": [SimpleNamespace(id="SYS.REQ_BRAKE"), SimpleNamespace(id="SYS.REQ_SPEED")],
        "application_types": [SimpleNamespace(name="Speed")],
        "implementation_types": [SimpleNamespace(name="uint8")],
        "base_types": [SimpleNamespace(name="uint8_base")],
    }
)


class TestReferenceCandidates:
    """The nearest names of a dangling reference of each target shape (``resolve.reference_candidates``)."""

    @pytest.mark.parametrize(
        ("group", "target", "sentence"),
        [
            pytest.param(
                "connector-port",
                "Sensor.pTemperatur",
                "Sensor.ports holds no 'pTemperatur'; nearest: pTemperature.",
                id="owner-dot-name",
            ),
            pytest.param(
                "connector-port",
                "Sensor.rTemperatur",
                "Sensor.ports holds no 'rTemperatur'; nearest: pTemperature.",
                id="a-port-of-another-owner-is-not-offered",
            ),
            pytest.param(
                "task-mapping-runnable",
                "Display.Shw",
                "Display.runnables holds no 'Shw'; nearest: Show.",
                id="task-mapping-runnable",
            ),
            pytest.param(
                "sequence-step-runnable",
                "T: Display.Shw",
                "Display.runnables holds no 'Shw'; nearest: Show.",
                id="task-prefix",
            ),
            pytest.param(
                "access-element",
                "ITemp.valu",
                "ITemp.data_elements holds no 'valu'; nearest: value.",
                id="access-element",
            ),
            pytest.param(
                "composition-delegation-port",
                "rTemperatur",
                "nearest in compositions.ports: rTemperatures, rTemperatureIn.",
                id="an-outer-port-with-no-role-reads-every-compositions-ports",
            ),
            pytest.param(
                "requirement",
                "SYS.REQ_BRAKF@2",
                "requirements holds no 'SYS.REQ_BRAKF'; nearest: SYS.REQ_BRAKE.",
                id="a-dotted-requirement-id-and-a-version",
            ),
            pytest.param(
                "trace.derived-from-unknown-target",
                "SYS.REQ_SPEEDS",
                "requirements holds no 'SYS.REQ_SPEEDS'; nearest: SYS.REQ_SPEED.",
                id="derived-from-a-requirement",
            ),
            pytest.param(
                "trace.derived-from-unknown-target",
                "swc:Sensr",
                "swc holds no 'Sensr'; nearest: Sensor.",
                id="derived-from-an-element",
            ),
            pytest.param(
                "core",
                "Core1",
                "hardware (core) holds no 'Core1'; nearest: Core0.",
                id="a-core-is-never-near-a-partition",
            ),
            pytest.param(
                "data-type",
                "Zebra",
                "application_types or implementation_types or base_types holds no 'Zebra' and nothing near it.",
                id="data-type",
            ),
            pytest.param("sequence-step-mapping", "T: Display.Show", "", id="exempt"),
        ],
    )
    def test_the_sentence(self, group: str, target: str, sentence: str) -> None:
        assert reference_candidates(_SNAPSHOT, group, target, reg.current_registry()) == sentence

    @pytest.mark.parametrize(
        ("roles", "sentence"),
        [
            pytest.param(
                (Role("data-type.value-type-undeclared-base", "base", "uint16"),),
                "base_types holds no 'uint8'; nearest: uint8_base.",
                id="a-value-type-base-reads-the-base-types-alone",
            ),
            pytest.param(
                (Role("interface.data-element-undeclared-type", "application_type", "ITemp"),),
                "application_types holds no 'uint8' and nothing near it.",
                id="a-prototype-reads-the-layer-of-its-field",
            ),
            pytest.param(
                (
                    Role("data-type.value-type-undeclared-base", "base", "uint16"),
                    Role("data-type.record-field-undeclared-type", "type", "Record"),
                ),
                "base_types or application_types holds no 'uint8'; nearest: uint8_base.",
                id="two-roles-read-both-their-layers",
            ),
            pytest.param(
                (Role("interface.data-element-undeclared-type", None, "ITemp"),),
                "application_types or implementation_types or base_types holds no 'uint8'; nearest: uint8_base.",
                id="a-role-with-no-layer-of-its-own-keeps-the-group-pool",
            ),
        ],
    )
    def test_a_data_type_reference_is_searched_in_the_layer_its_role_reads(
        self, roles: tuple[Role, ...], sentence: str
    ) -> None:
        """The ``data-type`` group spans three namespaces; a role resolves in one of them."""
        assert reference_candidates(_SNAPSHOT, "data-type", "uint8", reg.current_registry(), roles) == sentence

    @pytest.mark.parametrize(
        ("roles", "sentence"),
        [
            pytest.param(
                (Role("composition.delegation-unknown-port", "port", "Cluster"),),
                "Cluster.ports holds no 'rTemperatur'; nearest: rTemperatureIn.",
                id="its-own-compositions-ports-alone",
            ),
            pytest.param(
                (Role("composition.delegation-unknown-port", "port", "Cluster"),)
                + (Role("composition.delegation-unknown-port", "port", "Body"),),
                "nearest in compositions.ports: rTemperatures, rTemperatureIn.",
                id="two-compositions-read-every-compositions-ports",
            ),
        ],
    )
    def test_a_delegations_outer_port_is_searched_among_its_compositions_ports(
        self, roles: tuple[Role, ...], sentence: str
    ) -> None:
        """Never a component's port: an outer port resolves on its composition alone."""
        assert (
            reference_candidates(_SNAPSHOT, "composition-delegation-port", "rTemperatur", reg.current_registry(), roles)
            == sentence
        )

    @pytest.mark.parametrize(
        ("group", "role", "declared", "sentence"),
        [
            pytest.param(
                "connector-port",
                Role("connector.endpoint-unknown-port", "port", "C1"),
                "swc",
                "Twin.ports holds no 'pSpeedOu'; nearest: pSpeed.",
                id="a-connector-end-naming-a-component",
            ),
            pytest.param(
                "connector-port",
                Role("connector.endpoint-unknown-port", "port", "C1"),
                "composition",
                "Twin.ports holds no 'pSpeedOu'; nearest: pSpeedOut.",
                id="a-connector-end-naming-a-composition",
            ),
            pytest.param(
                "composition-delegation-port",
                Role("composition.delegation-unknown-port", "member_port", "Top"),
                "type",
                "Twin.ports holds no 'pSpeedOu'; nearest: pSpeed.",
                id="a-delegations-member-of-component-type",
            ),
            pytest.param(
                "composition-delegation-port",
                Role("composition.delegation-unknown-port", "member_port", "Top"),
                "composition",
                "Twin.ports holds no 'pSpeedOu'; nearest: pSpeedOut.",
                id="a-delegations-member-of-composition-type",
            ),
            pytest.param(
                "connector-port",
                Role("connector.endpoint-unknown-port", "port", "Elsewhere"),
                "swc",
                "Twin.ports holds no 'pSpeedOu'; nearest: pSpeedOut, pSpeed.",
                id="no-referrer-in-the-snapshot-keeps-both-layers",
            ),
        ],
    )
    def test_a_typed_port_is_searched_in_the_layer_its_end_declares(
        self, group: str, role: Role, declared: str, sentence: str
    ) -> None:
        """A component and a composition may share a name; the referring end's type field picks one."""
        end = {"composition" if declared == "composition" else "swc": "Twin", "port": "pSpeedOu"}
        member = {"type" if declared in ("swc", "type") else "composition": "Twin"}
        snapshot = SimpleNamespace(
            state={
                "swc": [SimpleNamespace(name="Twin", ports=[_member("pSpeed")], runnables=[])],
                "compositions": [
                    SimpleNamespace(name="Twin", ports=[_member("pSpeedOut")], members=[], delegations=[]),
                    SimpleNamespace(
                        name="Top",
                        ports=[],
                        members=[_member("m", **member)],
                        delegations=[_member("d", port="x", member="m", member_port="pSpeedOu")],
                    ),
                ],
                "connectors": [
                    SimpleNamespace(name="C1", from_=SimpleNamespace(**end), to=SimpleNamespace(swc="X", port="y"))
                ],
            }
        )
        assert reference_candidates(snapshot, group, "Twin.pSpeedOu", reg.current_registry(), (role,)) == sentence

    @pytest.mark.parametrize(
        ("roles", "sentence"),
        [
            pytest.param(
                (Role("composition.delegation-unknown-member", "member", "Cluster"),),
                "Cluster.members holds no 'Sensr'; nearest: Sensor.",
                id="its-own-compositions-members-alone",
            ),
            pytest.param((), "nearest in compositions.members: Sensor, Sensors.", id="no-role-reads-every-composition"),
        ],
    )
    def test_a_delegations_member_is_searched_among_its_compositions_members(
        self, roles: tuple[Role, ...], sentence: str
    ) -> None:
        snapshot = SimpleNamespace(
            state={
                "compositions": [
                    SimpleNamespace(name="Cluster", ports=[], members=[_member("Sensor")], delegations=[]),
                    SimpleNamespace(name="Body", ports=[], members=[_member("Sensors")], delegations=[]),
                ]
            }
        )
        assert (
            reference_candidates(snapshot, "composition-delegation-member", "Sensr", reg.current_registry(), roles)
            == sentence
        )

    def test_every_data_type_rule_has_a_role(self) -> None:
        rules = {rule for rule, mapping in RULE_CODES.items() if mapping.group == "data-type"}
        assert rules == set(ROLE_LAYERS) | set(ROLE_FIELD_LAYERS)


# A name a sibling field of the same object takes


def _element(kind: str, /, **values: Any) -> Any:
    return reg.current().element_kind(kind).model.model_validate(values)


def _composition(name: str, **values: Any) -> Any:
    return _element("composition", name=name, title=name, **values)


def _typed_interface(**data_element: Any) -> Any:
    return _element("sender_receiver", name="I", kind="sender_receiver", data_elements=[{"name": "e", **data_element}])


def _typed_component(**variable: Any) -> Any:
    variables = [{"name": "V", "access": "implicit", **variable}]
    return _element("swc", name="C", type="application", variables=variables)


def _subject(layer: str, element: str, *steps: str) -> Address:
    """An address of fields and member names by turns, ending in the field that names the target."""
    path = tuple(FieldStep(step) if index % 2 == 0 else MemberStep(step) for index, step in enumerate(steps))
    return Address(layer, element, path)


def _data_element_role(field: str) -> Role:
    subject = _subject("interfaces", "I", "data_elements", "e", field)
    return Role("interface.data-element-undeclared-type", field, "I", subject)


def _variable_role(field: str) -> Role:
    return Role("swc.variable.undeclared-type", field, "C", _subject("swc", "C", "variables", "V", field))


_UINT8 = _element("value_type", name="uint8", kind="value_type", base="uint8_base")
_SPEED = _element("application_type", name="Speed", kind="application_type")


#: The layer each type field of the advice reads, written out so that the sentence is not derived twice.
_LAYER_READ = {
    "application_type": "application_types",
    "implementation_type": "implementation_types",
    "type": "swc",
    "swc": "swc",
    "composition": "compositions",
}


def _advice(target: str, sibling: str, field: str, objects: str) -> str:
    return (
        f"{_LAYER_READ[sibling]} holds '{target}': give it as `{sibling}` instead of `{field}`. "
        f"In an existing {objects} the two fields change together: update it whole, and {REST_AS_HELD}."
    )


class TestANameASiblingFieldTakes:
    """Advice first where a sibling field of the same object takes the name, and silence where that is not shown."""

    @staticmethod
    def _sentence(target: str, *roles: Role, group: str = "data-type", **layers: list[Any]) -> str:
        return reference_candidates(SimpleNamespace(state=layers), group, target, reg.current(), roles)

    @pytest.mark.parametrize(
        ("field", "target", "sentence"),
        [
            pytest.param(
                "application_type",
                "uint8",
                _advice("uint8", "implementation_type", "application_type", "data element"),
                id="an-implementation-type",
            ),
            pytest.param(
                "implementation_type",
                "Speed",
                _advice("Speed", "application_type", "implementation_type", "data element"),
                id="an-application-type",
            ),
            pytest.param(
                "application_type",
                "uint9",
                "application_types holds no 'uint9' and nothing near it.",
                id="a-near-name-in-the-siblings-layer-is-no-match",
            ),
            pytest.param(
                "application_type",
                "Zebra",
                "application_types holds no 'Zebra' and nothing near it.",
                id="a-name-that-is-nowhere",
            ),
        ],
    )
    def test_a_data_element(self, field: str, target: str, sentence: str) -> None:
        interface = _typed_interface(**{field: target})
        layers = {"interfaces": [interface], "implementation_types": [_UINT8], "application_types": [_SPEED]}
        assert self._sentence(target, _data_element_role(field), **layers) == sentence

    def test_the_exact_name_comes_before_the_near_ones(self) -> None:
        answer = self._sentence(
            "uint8",
            _data_element_role("application_type"),
            interfaces=[_typed_interface(application_type="uint8")],
            implementation_types=[_UINT8],
            application_types=[_element("application_type", name="uint8_A", kind="application_type")],
        )
        assert answer == (
            _advice("uint8", "implementation_type", "application_type", "data element")
            + " application_types holds no 'uint8'; nearest: uint8_A."
        )

    def test_several_referrers_with_the_same_two_fields(self) -> None:
        answer = self._sentence(
            "uint8",
            _data_element_role("application_type"),
            _variable_role("application_type"),
            interfaces=[_typed_interface(application_type="uint8")],
            swc=[_typed_component(application_type="uint8")],
            implementation_types=[_UINT8],
        )
        assert answer == _advice("uint8", "implementation_type", "application_type", "data element or variable")

    def test_a_referrer_without_the_sibling_silences_the_advice(self) -> None:
        """A record field takes an application type alone, so this finding may need a new one."""
        record = _element("record", name="R", kind="record", fields=[{"name": "f", "type": "uint8"}])
        field = Role(
            "data-type.record-field-undeclared-type",
            "type",
            "R",
            _subject("application_types", "R", "fields", "f", "type"),
        )
        answer = self._sentence(
            "uint8",
            _data_element_role("application_type"),
            field,
            interfaces=[_typed_interface(application_type="uint8")],
            application_types=[record],
            implementation_types=[_UINT8],
        )
        assert answer == "application_types holds no 'uint8' and nothing near it."

    def test_a_required_field_is_not_exchanged(self) -> None:
        """A value type must state its ``base``: the compu method of that name is no substitute for it."""
        unresolved = _element("value_type", name="T", kind="value_type", base="Scale")
        method = _element("linear", name="Scale", kind="linear", unit="Volt")
        role = Role("data-type.value-type-undeclared-base", "base", "T", _subject("implementation_types", "T", "base"))
        answer = self._sentence("Scale", role, implementation_types=[unresolved], compu_methods=[method])
        assert answer == "base_types holds no 'Scale' and nothing near it."

    def test_two_required_references_are_not_exchanged(self) -> None:
        """A mapping entry states both its sides, so neither field replaces the other."""
        mapping = _element("mapping_set", name="M", maps=[{"application": "uint8", "implementation": "uint8"}])
        role = Role(
            "mapping-set.unknown-application",
            "application",
            "M",
            _subject("mapping_sets", "M", "maps", "uint8", "application"),
        )
        answer = self._sentence("uint8", role, mapping_sets=[mapping], implementation_types=[_UINT8])
        assert answer == "application_types holds no 'uint8' and nothing near it."

    def test_references_that_stand_side_by_side_are_not_exchanged(self) -> None:
        """An application type may name a unit and a compu method at once: they are two statements."""
        unresolved = _element("application_type", name="T", kind="application_type", unit_ref="Scale")
        method = _element("linear", name="Scale", kind="linear", unit="Volt")
        role = Role("data-type.unknown-unit", "unit_ref", "T", _subject("application_types", "T", "unit_ref"))
        answer = self._sentence("Scale", role, application_types=[unresolved], compu_methods=[method])
        assert "give it as" not in answer

    def test_a_pointer_is_advised_for_a_data_element_and_never_for_a_variable(self) -> None:
        pointer = _element("pointer", name="P", kind="pointer", target="uint8")
        alias = _element("reference_type", name="Alias", kind="reference_type", base="P")
        layers = {
            "interfaces": [_typed_interface(application_type="Alias")],
            "swc": [_typed_component(application_type="Alias")],
            "implementation_types": [_UINT8, pointer, alias],
        }
        assert self._sentence("Alias", _data_element_role("application_type"), **layers) == _advice(
            "Alias", "implementation_type", "application_type", "data element"
        )
        assert (
            self._sentence("Alias", _variable_role("application_type"), **layers)
            == "application_types holds no 'Alias' and nothing near it."
        )

    @pytest.mark.parametrize(
        ("target", "is_advised"),
        [
            pytest.param("Middle", True, id="a-composition-beside-it"),
            pytest.param("Inner", False, id="the-composition-itself"),
            pytest.param("Outer", False, id="a-composition-around-it-at-two-levels"),
        ],
    )
    @pytest.mark.parametrize("place", ["member", "endpoint"])
    def test_a_composition_is_never_advised_inside_itself(self, place: str, target: str, is_advised: bool) -> None:
        """Both the member of a composition and the endpoint of a connector drawn inside it.

        ``Outer`` holds ``Between``, which holds ``Inner``, where the dangling name stands.
        """
        member = [{"name": "m", "type": target}] if place == "member" else []
        ends = {"from": {"swc": target, "port": "p"}, "to": {"swc": "C", "port": "r"}}
        layers = {
            "compositions": [
                _composition("Inner", members=member),
                _composition("Between", members=[{"name": "i", "composition": "Inner"}]),
                _composition("Outer", members=[{"name": "b", "composition": "Between"}]),
                _composition("Middle"),
            ],
            "connectors": [_element("connector", name="L", composition="Inner", **ends)],
            "swc": [],
        }
        if place == "member":
            role = Role(
                "composition.member-unknown-type",
                "type",
                "Inner",
                _subject("compositions", "Inner", "members", "m", "type"),
            )
            group, field, words = "composition-member-type", "type", "composition member"
        else:
            subject = Address("connectors", "L", (FieldStep("from"), FieldStep("swc")))
            role = Role("connector.endpoint-unknown-swc", "swc", "L", subject)
            group, field, words = "connector-swc", "swc", "connector endpoint"
        assert self._sentence(target, role, group=group, **layers) == (
            _advice(target, "composition", field, words)
            if is_advised
            else f"swc holds no '{target}' and nothing near it."
        )

    def test_a_connector_naming_no_composition_is_drawn_inside_the_root(self) -> None:
        ends = {"from": {"swc": "Root", "port": "p"}, "to": {"swc": "C", "port": "r"}}
        subject = Address("connectors", "L", (FieldStep("from"), FieldStep("swc")))
        answer = self._sentence(
            "Root",
            Role("connector.endpoint-unknown-swc", "swc", "L", subject),
            group="connector-swc",
            connectors=[_element("connector", name="L", **ends)],
            compositions=[_composition("Aside"), _composition("Root", root=True)],
        )
        assert answer == "swc holds no 'Root' and nothing near it."


class _Counted(list):
    """A layer that counts the elements read out of it."""

    def __init__(self, elements: list[Any], read: Callable[[], None]) -> None:
        super().__init__(elements)
        self._read = read

    def __iter__(self) -> Iterator[Any]:
        for element in super().__iter__():
            self._read()
            yield element


class _CountedComposition:
    """A composition that is not the root and counts how often that or what is in it is asked."""

    def __init__(self, name: str, read: Callable[[], None], inside: list[str]) -> None:
        self.name = name
        self._read = read
        self._members = [SimpleNamespace(composition=each) for each in inside]

    @property
    def members(self) -> list[Any]:
        self._read()
        return self._members

    @property
    def root(self) -> bool:
        self._read()
        return False


class _CountedReferenceType:
    """A reference type that counts how often its kind is asked."""

    def __init__(self, name: str, base: str, read: Callable[[], None]) -> None:
        self.name = name
        self.base = base
        self._read = read

    @property
    def kind(self) -> str:
        self._read()
        return "reference_type"


#: A group, one role per referrer and the model they stand in.
_ManyReferrers = tuple[str, list[Role], dict[str, list[Any]]]


def _many_interfaces(count: int, read: Callable[[], None]) -> _ManyReferrers:
    def role(name: str) -> Role:
        subject = _subject("interfaces", name, "data_elements", "e", "application_type")
        return Role("interface.data-element-undeclared-type", "application_type", name, subject)

    elements = [{"name": "e", "application_type": "uint8"}]
    names = [f"I{index}" for index in range(count)]
    interfaces = [_element("sender_receiver", name=n, kind="sender_receiver", data_elements=elements) for n in names]
    return "data-type", [role(name) for name in names], {"interfaces": interfaces, "implementation_types": [_UINT8]}


def _one_interface_with_many_elements(count: int, read: Callable[[], None]) -> _ManyReferrers:
    def role(name: str) -> Role:
        subject = _subject("interfaces", "I", "data_elements", name, "application_type")
        return Role("interface.data-element-undeclared-type", "application_type", "I", subject)

    names = [f"e{index}" for index in range(count)]
    elements = [{"name": name, "application_type": "uint8"} for name in names]
    interface = _element("sender_receiver", name="I", kind="sender_receiver", data_elements=elements)
    return "data-type", [role(name) for name in names], {"interfaces": [interface], "implementation_types": [_UINT8]}


def _many_variables(count: int, read: Callable[[], None]) -> _ManyReferrers:
    """Each component's variable asks whether the type ends at a pointer, at the end of as many reference types."""

    def role(name: str) -> Role:
        subject = _subject("swc", name, "variables", "V", "application_type")
        return Role("swc.variable.undeclared-type", "application_type", name, subject)

    names = [f"C{index}" for index in range(count)]
    variables = [{"name": "V", "access": "implicit", "application_type": "uint8"}]
    components = [_element("swc", name=name, type="application", variables=variables) for name in names]
    chain = ["uint8", *(f"T{name}" for name in names), "End"]
    types = [_CountedReferenceType(name, base, read) for name, base in zip(chain, chain[1:], strict=False)]
    end = _element("value_type", name="End", kind="value_type", base="uint8_base")
    return "data-type", [role(name) for name in names], {"swc": components, "implementation_types": [*types, end]}


def _many_connectors(count: int, read: Callable[[], None]) -> _ManyReferrers:
    """Each connector is drawn inside the root, the last of as many compositions; the target holds the others."""

    def role(name: str) -> Role:
        subject = Address("connectors", name, (FieldStep("from"), FieldStep("swc")))
        return Role("connector.endpoint-unknown-swc", "swc", name, subject)

    ends = {"from": {"swc": "uint8", "port": "p"}, "to": {"swc": "C", "port": "r"}}
    names = [f"L{index}" for index in range(count)]
    inside = [f"B{name}" for name in names]
    compositions = [_CountedComposition("uint8", read, inside), *(_CountedComposition(b, read, []) for b in inside)]
    connectors = [_element("connector", name=name, **ends) for name in names]
    layers = {"connectors": connectors, "compositions": [*compositions, _composition("Root", root=True)]}
    return "connector-swc", [role(name) for name in names], layers


class TestTheCostOfTheAdvice:
    """The elements read and the identities compared grow with the referrers, not with their square."""

    @pytest.mark.parametrize(
        "model", [_many_interfaces, _one_interface_with_many_elements, _many_variables, _many_connectors]
    )
    def test_it_grows_evenly_with_the_referrers(
        self, model: Callable[[int, Callable[[], None]], _ManyReferrers], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        steps = [0]
        reached: set[str] = set()
        compare, identify = address_mod.identity_key, resolve_mod.member_identity_of

        def read() -> None:
            steps[0] += 1

        def compared(value: Any) -> Any:
            reached.add("identity_key")
            read()
            return compare(value)

        def identified(*args: Any) -> Any:
            reached.add("member_identity_of")
            read()
            return identify(*args)

        monkeypatch.setattr(address_mod, "identity_key", compared)
        monkeypatch.setattr(resolve_mod, "member_identity_of", identified)

        def cost(count: int) -> int:
            group, roles, layers = model(count, read)
            counted = {layer: _Counted(elements, read) for layer, elements in layers.items()}
            steps[0] = 0
            found = reference_candidates(SimpleNamespace(state=counted), group, "uint8", reg.current(), roles)
            assert "instead of" in found
            return steps[0]

        few, more, most = cost(10), cost(20), cost(30)
        # A count that stands still grows evenly too: the count moves, and what was patched in is on the path.
        assert more > few
        in_a_list = model is not _many_connectors
        assert reached == {"identity_key", *(["member_identity_of"] if in_a_list else [])}
        assert most - more == more - few

    def test_the_first_referrer_without_the_sibling_ends_the_search(self, monkeypatch: pytest.MonkeyPatch) -> None:
        resolved: list[Address] = []
        resolve = resolve_mod.resolve_address

        def recorded(address: Address, *args: Any, **kwargs: Any) -> Any:
            resolved.append(address)
            return resolve(address, *args, **kwargs)

        monkeypatch.setattr(resolve_mod, "resolve_address", recorded)
        group, roles, layers = _many_interfaces(5, lambda: None)
        record = _element("record", name="R", kind="record", fields=[{"name": "f", "type": "uint8"}])
        subject = _subject("application_types", "R", "fields", "f", "type")
        silencing = Role("data-type.record-field-undeclared-type", "type", "R", subject)
        snapshot = SimpleNamespace(state={**layers, "application_types": [record]})
        found = reference_candidates(snapshot, group, "uint8", reg.current(), [silencing, *roles])
        assert found == "application_types holds no 'uint8' and nothing near it."
        assert resolved == [subject]


def _operation(operation: str, layer: str, element: str, *steps: str, value: Any) -> dict[str, Any]:
    address: dict[str, Any] = {"layer": layer, "element": element}
    if steps:
        address["path"] = [{"field": s} if index % 2 == 0 else {"member": s} for index, s in enumerate(steps)]
    return {"operation": operation, "address": address, "value": value}


def _remove(layer: str, element: str, *steps: str) -> dict[str, Any]:
    operation = _operation("remove", layer, element, *steps, value=None)
    return {key: each for key, each in operation.items() if key != "value"}


def _speed(**type_field: str) -> dict[str, Any]:
    steps = ("data_elements", "vehicleSpeed")
    value = {"name": "vehicleSpeed", "asil": "QM", **type_field}
    return _operation("update", "interfaces", "IVehicleOperatingState", *steps, value=value)


def _names_the_lost_type_alone(answer: dict[str, Any]) -> None:
    """Hold the refusal of a change set that took ``VehicleSpeed_Kmh`` away and left its data element behind."""
    assert answer["error"] == "broken-reference"
    assert "element 'vehicleSpeed' references undeclared type 'VehicleSpeed_Kmh'" in answer["message"]
    assert "application_types holds no 'VehicleSpeed_Kmh'" in answer["message"]
    assert "give it as" not in answer["message"]


def _new_interface(**data_element: Any) -> dict[str, Any]:
    """The change set of the report: an interface whose one data element names a type."""
    value = {
        "name": "IHillHoldRequest",
        "kind": "sender_receiver",
        "data_elements": [{"name": "request", **data_element}],
    }
    return _operation("create", "interfaces", "IHillHoldRequest", value=value)


def _temperature(**type_field: str) -> dict[str, Any]:
    steps = ("data_elements", "temperature")
    return _operation("update", "interfaces", "IBrakeTemperature", *steps, value={"name": "temperature", **type_field})


def _snapshot_argument(**type_field: str) -> dict[str, Any]:
    steps = ("operations", "ReadSnapshot", "arguments", "snapshot")
    value = {"name": "snapshot", "direction": "out", **type_field}
    return _operation("update", "interfaces", "IBrakeDiagnostics", *steps, value=value)


def _new_variable(**type_field: str) -> dict[str, Any]:
    value = {"name": "Held", "access": "implicit", **type_field}
    return _operation("create", "swc", "BrakeController", "variables", "Held", value=value)


def _chassis_member(name: str, **type_field: str) -> dict[str, Any]:
    return _operation("update", "compositions", "Chassis", "members", name, value={"name": name, **type_field})


def _endpoint(side: str, port: str, **type_field: str) -> dict[str, Any]:
    return _operation("update", "connectors", "ControllerToSubsystem", side, value={"port": port, **type_field})


#: ``kind -> {reference field: a name its layer holds and the other field's does not}``: every kind
#: of object with two reference fields of which it takes exactly one.
_EXCHANGES: dict[str, dict[str, str]] = {
    "data_element": {"application_type": "BrakeTemperature_C", "implementation_type": "uint8"},
    "argument": {"application_type": "VehicleSpeed_Kmh", "implementation_type": "uint8"},
    "variable": {"application_type": "VehicleSpeed_Kmh", "implementation_type": "uint8"},
    "composition_member": {"type": "BrakeController", "composition": "BrakeSubsystem"},
    "connector_endpoint": {"swc": "BrakeController", "composition": "BrakeSubsystem"},
}

#: The kinds with references to more than one layer that never exchange them, with the reason.
_NO_EXCHANGE = {
    "application_type": "its three references are independent, and an undeclared one is no broken-reference",
    "value_type": "`base` is required",
    "reference_type": "`base` is required",
    "map": "both sides are required",
}


def _typed_by(kind: str, field: str, name: str) -> dict[str, Any]:
    """The operation that gives *name* in *field* of an object of *kind*."""
    if kind == "composition_member":
        return _chassis_member(name, **{field: name})
    if kind == "connector_endpoint":
        side, port = ("from", "pBrakeRequest") if name == "BrakeController" else ("to", "rBrakeRequest")
        return _endpoint(side, port, **{field: name})
    compose = {"data_element": _temperature, "argument": _snapshot_argument, "variable": _new_variable}[kind]
    return compose(**{field: name})


class TestTheAdviceThroughTheEngine:
    """The refusal of a change set carries the advice, and the change set that follows it is accepted."""

    @pytest.fixture
    def bench(self, tmp_path: Path) -> Path:
        return copy_agent_task_bench(tmp_path)

    @staticmethod
    def _answer(project: Path, *operations: dict[str, Any]) -> dict[str, Any]:
        baseline = handle_request({"operation": "discover", "form": "baseline"}, project=project)["baseline"]
        request = {"operation": "change_set", "baseline": baseline, "operations": list(operations)}
        return handle_request(request, project=project)

    def test_the_reported_change_set(self, bench: Path) -> None:
        refused = self._answer(bench, _new_interface(application_type="uint8"))
        assert refused["error"] == "broken-reference"
        message = refused["message"]
        assert message.startswith("Interface 'IHillHoldRequest' element 'request' references undeclared type 'uint8'. ")
        assert message.endswith(_advice("uint8", "implementation_type", "application_type", "data element"))
        assert self._answer(bench, _new_interface(implementation_type="uint8"))["status"] == "staged"

    @pytest.mark.parametrize(
        ("kind", "wrong", "right"),
        [
            (kind, wrong, right)
            for kind, names in _EXCHANGES.items()
            for wrong in names
            for right in names
            if wrong != right
        ],
    )
    def test_the_advice_followed_is_accepted(self, bench: Path, kind: str, wrong: str, right: str) -> None:
        name = _EXCHANGES[kind][right]
        refused = self._answer(bench, _typed_by(kind, wrong, name))
        assert refused["error"] == "broken-reference"
        assert _advice(name, right, wrong, kind.replace("_", " ")) in refused["message"]
        assert self._answer(bench, _typed_by(kind, right, name))["status"] == "staged"

    def test_the_advice_followed_keeps_the_other_fields(self, bench: Path) -> None:
        """A value of the name and the type alone would be accepted too, and would clear what the element holds."""
        address = _speed()["address"]
        held = handle_request({"operation": "read", "address": address, "form": "full"}, project=bench)["value"]
        short = {"name": "vehicleSpeed", "application_type": "uint8"}
        message = self._answer(bench, {"operation": "update", "address": address, "value": short})["message"]
        assert message.index("give it as `implementation_type`") < message.index(REST_AS_HELD)

        followed = {**held, "application_type": None, "implementation_type": "uint8"}
        delta = self._answer(bench, {"operation": "update", "address": address, "value": followed})["delta"]

        changed = {entry["address"]["path"][-1]["field"] for entry in delta}
        assert changed == {"application_type", "implementation_type"}
        cut = {"name": "vehicleSpeed", "implementation_type": "uint8"}
        lost = self._answer(bench, {"operation": "update", "address": address, "value": cut})["delta"]
        assert "asil" in {entry["address"]["path"][-1]["field"] for entry in lost}

    def test_every_kind_with_two_reference_layers_is_classified(self) -> None:
        """The kinds that exchange their fields are those the contract gives a ``type-form`` rule."""
        kinds = {
            kind.kind
            for kind in reg.current().kinds.values()
            if len({field.reference.layer for field in kind.fields if field.reference is not None}) > 1
        }
        assert kinds == set(_EXCHANGES) | set(_NO_EXCHANGE)
        contract_rules = [rule for rule in load_contract()["rules"] if rule["id"].endswith(".type-form")]
        assert {applied.rpartition(".")[2] for rule in contract_rules for applied in rule["appliesTo"]} == set(
            _EXCHANGES
        )

    def test_a_type_the_same_change_set_creates(self, bench: Path) -> None:
        value = {"name": "HoldFlag", "kind": "value_type", "base": "uint8_base"}
        create = _operation("create", "implementation_types", "HoldFlag", value=value)
        refused = self._answer(bench, create, _new_interface(application_type="HoldFlag"))
        assert refused["message"].endswith(
            _advice("HoldFlag", "implementation_type", "application_type", "data element")
        )
        assert self._answer(bench, create, _new_interface(implementation_type="HoldFlag"))["status"] == "staged"

    def test_an_exchanged_type_may_still_need_a_pair(self, bench: Path) -> None:
        """The advice repairs the reference; a port's simple application type needs a pair in a mapping set besides."""
        port = {"name": "pWheel", "direction": "provide", "interface": "IHillHoldRequest"}
        around = (
            _operation("create", "application_types", "Wheel_A", value={"name": "Wheel_A", "kind": "application_type"}),
            _operation("create", "swc", "BrakeController", "ports", "pWheel", value=port),
        )
        refused = self._answer(bench, *around, _new_interface(implementation_type="Wheel_A"))
        assert _advice("Wheel_A", "application_type", "implementation_type", "data element") in refused["message"]

        exchanged = (*around, _new_interface(application_type="Wheel_A"))
        unpaired = self._answer(bench, *exchanged)
        assert unpaired["error"] == "consistency-violation"
        assert "pairs it with an implementation type" in unpaired["message"]

        pair = {"application": "Wheel_A", "implementation": "uint16"}
        mapped = _operation("create", "mapping_sets", "BrakeThermalMappings", "maps", "Wheel_A", value=pair)
        assert self._answer(bench, *exchanged, mapped)["status"] == "staged"

    def test_a_type_the_same_change_set_removes_is_not_advised(self, bench: Path) -> None:
        """The staged model is read, where the removed type is gone."""
        value = {"name": "HoldFlag", "kind": "value_type", "base": "uint8_base"}
        path = bench / "model" / "data_types" / "implementation" / "HoldFlag.yaml"
        path.write_text("".join(f"{key}: {each}\n" for key, each in value.items()), encoding="utf-8", newline="\n")
        remove = {"operation": "remove", "address": {"layer": "implementation_types", "element": "HoldFlag"}}
        refused = self._answer(bench, remove, _new_interface(application_type="HoldFlag"))
        assert refused["message"].endswith("application_types holds no 'HoldFlag' and nothing near it.")

    @staticmethod
    def _twin(bench: Path) -> None:
        """An implementation type with the name of an application type, which a model may hold."""
        value = {"name": "VehicleSpeed_Kmh", "kind": "value_type", "base": "uint16_base"}
        write_model_element(bench / "model", value)

    def test_a_forgotten_referrer_of_a_renamed_type_is_not_sent_to_a_twin(self, bench: Path) -> None:
        """The answer must not trade the application type of the element for another thing of its old name."""
        self._twin(bench)
        pair = {"application": "Speed", "implementation": "uint16"}
        renamed = (
            _operation("create", "application_types", "Speed", value={"name": "Speed", "kind": "application_type"}),
            _operation("create", "mapping_sets", "BrakeThermalMappings", "maps", "Speed", value=pair),
            _remove("mapping_sets", "BrakeThermalMappings", "maps", "VehicleSpeed_Kmh"),
            _remove("application_types", "VehicleSpeed_Kmh"),
        )
        _names_the_lost_type_alone(self._answer(bench, *renamed))
        assert self._answer(bench, *renamed, _speed(application_type="Speed"))["status"] == "staged"

    def test_a_forgotten_referrer_of_a_removed_type_is_not_sent_to_a_twin(self, bench: Path) -> None:
        self._twin(bench)
        removed = (
            _remove("mapping_sets", "BrakeThermalMappings", "maps", "VehicleSpeed_Kmh"),
            _remove("application_types", "VehicleSpeed_Kmh"),
        )
        _names_the_lost_type_alone(self._answer(bench, *removed))

    def test_a_type_replaced_by_one_of_its_name_is_not_advised(self, bench: Path) -> None:
        """A replacement cannot be told from a second rename into the free name, so it gets the plain refusal."""
        value = {"name": "VehicleSpeed_Kmh", "kind": "value_type", "base": "uint16_base"}
        replaced = (
            _operation("create", "implementation_types", "VehicleSpeed_Kmh", value=value),
            _remove("mapping_sets", "BrakeThermalMappings", "maps", "VehicleSpeed_Kmh"),
            _remove("application_types", "VehicleSpeed_Kmh"),
        )
        _names_the_lost_type_alone(self._answer(bench, *replaced))

    def test_a_second_rename_into_the_free_name_is_not_advised(self, bench: Path) -> None:
        """The created implementation type is another type renamed, so the referrer belongs to the new name."""
        value = {"name": "VehicleSpeed_T", "kind": "value_type", "base": "uint16_base"}
        write_model_element(bench / "model", value)
        pair = {"application": "Speed", "implementation": "VehicleSpeed_Kmh"}
        renamed = (
            _operation("create", "application_types", "Speed", value={"name": "Speed", "kind": "application_type"}),
            _operation(
                "create", "implementation_types", "VehicleSpeed_Kmh", value={**value, "name": "VehicleSpeed_Kmh"}
            ),
            _remove("implementation_types", "VehicleSpeed_T"),
            _operation("create", "mapping_sets", "BrakeThermalMappings", "maps", "Speed", value=pair),
            _remove("mapping_sets", "BrakeThermalMappings", "maps", "VehicleSpeed_Kmh"),
            _remove("application_types", "VehicleSpeed_Kmh"),
        )
        _names_the_lost_type_alone(self._answer(bench, *renamed))
        assert self._answer(bench, *renamed, _speed(application_type="Speed"))["status"] == "staged"

    def test_a_variable_is_not_sent_to_a_pointer(self, bench: Path) -> None:
        """The rule that stands behind the silence: the exchanged field is refused too."""
        refused = self._answer(bench, _new_variable(application_type="SnapshotBuffer_Ptr"))
        assert refused["message"].endswith("application_types holds no 'SnapshotBuffer_Ptr' and nothing near it.")
        exchanged = self._answer(bench, _new_variable(implementation_type="SnapshotBuffer_Ptr"))
        assert exchanged["error"] == "consistency-violation"
