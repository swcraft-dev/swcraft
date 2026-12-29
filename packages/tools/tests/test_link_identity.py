"""The leaf of a link's identity: the linkable targets, the site addresses, the document and the exact dump."""

from __future__ import annotations

from pathlib import Path

from repo_scripts import AGENT_TASK_BENCH
from swcraft_tools import trace
from swcraft_tools.link_identity import document_of, dump_json, linkable_targets, site_target
from swcraft_tools.model_state import ModelState, load_model_state
from swcraft_tools.schema import Requirement
from swcraft_tools.trace_address import TargetAddress, address_order_key, exact_decimal
from trace_models import TraceModel, port, runnable


def _state(model: TraceModel, tmp_path: Path) -> ModelState:
    return load_model_state(model.write(tmp_path / "model"))


def test_a_requirements_document_is_its_stripped_value_and_an_empty_one_is_none() -> None:
    """``document_of``: what the store's files, the link view and Apply's re-check group a requirement by."""

    def document(value: str | None) -> str | None:
        return document_of(
            Requirement(
                id="SR-1",
                title="Brake torque",
                description="Limit it.",
                version=1,
                source="architecture",
                document=value,
            )
        )

    assert document(" Spec ") == "Spec"
    assert document("spec") == "spec"
    assert document("   ") is None
    assert document("") is None
    assert document(None) is None


def test_a_site_target_names_a_members_component_as_its_owner() -> None:
    """``site_target``: the one builder of a link site's address, for the store, Apply and the confirmation."""
    state = load_model_state(AGENT_TASK_BENCH / "model")
    for layer, element, site in trace.link_sites_of_state(state.layers):
        target = site_target(layer, element, site)
        kind = trace.site_kind(layer, element, site)
        if site.owner is None:
            assert target == TargetAddress(kind, None, element.name)
        else:
            assert target == TargetAddress(kind, element.name, site.owner[1])
        assert trace.site_kind_layer(target.kind) == layer


def test_exact_decimal_and_dump_json_write_an_integer_of_any_width_exactly() -> None:
    value = trace.parse_link("x@" + "12345678901234567890" * 300).version
    assert value is not None
    assert exact_decimal(value) == "12345678901234567890" * 300
    assert exact_decimal(-(10**7000)) == "-1" + "0" * 7000
    assert dump_json({"a": [value, True, 3]}) == '{"a": [' + "12345678901234567890" * 300 + ", true, 3]}"


def _every_kind_and_the_stubs() -> TraceModel:
    model = TraceModel()
    model.sr_interface("ISig", [("value", "")])
    model.cs_interface("ICall", [("op", "")])
    model.external_interface("IOutside", data_elements=["x"])
    model.component("Ctl", ports=[port("pOut", interface="ISig")], runnables=[runnable("Run")])
    model.component("Outside", external=True, ports=[port("pIn")], runnables=[runnable("Far")])
    model.composition("Root")
    model.hardware("Cpu", "processor")
    model.hardware("Core0", "core")
    model.hardware("Ram", "memory")
    model.hardware("Part", "partition")
    model.task("Cyclic", partition="Part")
    return model


def test_the_linkable_targets_are_every_kind_and_no_stub_in_the_address_order(tmp_path: Path) -> None:
    targets = linkable_targets(_state(_every_kind_and_the_stubs(), tmp_path))
    addresses = [target.address for target in targets]
    assert sorted(addresses, key=address_order_key) == addresses
    assert set(addresses) == {
        TargetAddress("swc", None, "Ctl"),
        TargetAddress("port", "Ctl", "pOut"),
        TargetAddress("runnable", "Ctl", "Run"),
        TargetAddress("interface", None, "ISig"),
        TargetAddress("interface", None, "ICall"),
        TargetAddress("composition", None, "Root"),
        TargetAddress("task", None, "Cyclic"),
        TargetAddress("processor", None, "Cpu"),
        TargetAddress("core", None, "Core0"),
        TargetAddress("memory", None, "Ram"),
        TargetAddress("partition", None, "Part"),
    }
    assert all(target.element.name == target.address.name for target in targets)
