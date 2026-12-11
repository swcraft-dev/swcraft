"""The witness table: every cross-element rule fired on a broken model, held to its layers and to the emission scan."""

from __future__ import annotations

import ast
import copy
import sys
import types
from collections.abc import Callable, Iterator
from typing import Any

import pytest
import rule_witnesses
from emission_scan import cross_element_layer_failures, emission_layers
from model_contract_fixtures import load_binding, load_contract, unknown_key_applies_to, unknown_key_rule
from model_registry_support import base_type_with_a_stray_key, opened_registry
from rule_witnesses import (
    FINDING,
    ISSUE,
    NAMED_NOT_OPEN,
    OPEN_NOT_NAMED,
    ORDER,
    RESULT,
    WITNESSES,
    Observation,
    Recorder,
    Witness,
    base_failures,
    call_nodes,
    cross_element_rules,
    fold_readings,
    index_module,
    inventory_failures,
    minting_failures,
    observe,
    outside_inventory,
    row_failures,
    run_witness,
    scan_parity_failures,
    shipped_site_readings,
    table_row_failures,
    translations,
    unknown_key_scope_failures,
    unreached_nodes,
)
from swcraft_tools.model_registry import current_registry, production_registry

DECLARED = cross_element_rules(load_contract())
ROWS = [(rule, index, row) for rule, rows in WITNESSES.items() for index, row in enumerate(rows)]


def _observed() -> list[Observation]:
    return [observation for observations in observe().values() for observation in observations]


def test_the_untouched_base_fires_nothing() -> None:
    assert base_failures(run_witness(rule_witnesses.BASE, translations())) == []


def test_the_table_holds_exactly_the_declared_rules() -> None:
    assert inventory_failures(WITNESSES, DECLARED) == []


def test_a_rule_mapped_to_no_row_is_caught() -> None:
    rule = sorted(WITNESSES)[0]
    assert inventory_failures({**WITNESSES, rule: ()}, DECLARED) == [f"{rule} has no witness row"]


@pytest.mark.parametrize(("rule", "index", "row"), ROWS, ids=[f"{rule}-{index}" for rule, index, _ in ROWS])
def test_each_row_fires_its_rule_at_exactly_its_layers(rule: str, index: int, row: Witness) -> None:
    assert row_failures(rule, row, observe()[(rule, index)], DECLARED[rule]) == []


def test_every_call_node_is_reached() -> None:
    assert unreached_nodes(call_nodes(), _observed()) == []


def test_no_row_fires_a_rule_outside_the_inventory() -> None:
    assert outside_inventory(_observed(), DECLARED) == []


def test_the_observations_equal_the_scans_reading_site_by_site() -> None:
    assert scan_parity_failures(shipped_site_readings(), _observed()) == []


def test_the_per_site_reading_folds_into_the_scans_own_answer() -> None:
    assert fold_readings(shipped_site_readings()) == emission_layers()


def test_every_relay_forwards_a_record_of_its_own_rule() -> None:
    """Both relay shapes are found among the rows, and each relay keeps its source's rule and minter."""
    shapes = set()
    for observation in _observed():
        relayed = observation.relay_of
        if relayed is not None:
            shapes.add(relayed.kind)
            assert relayed.kind in (RESULT, FINDING)
            assert observation.minter is relayed.minter
            assert relayed.rule == observation.rule or translations().get(relayed.rule) == observation.rule
    assert shapes == {RESULT, FINDING}


def test_every_callable_bound_rule_is_minted_in_its_bound_callable() -> None:
    assert minting_failures(load_contract(), load_binding(), _observed()) == []


def test_every_table_rule_is_bound_to_its_tables_row() -> None:
    assert table_row_failures(load_binding()) == []


def test_a_rule_bound_to_the_entry_point_that_relays_it_is_caught() -> None:
    """The connector check's issues alone fail the perturbed binding: each carries its relayed result's minter."""
    binding = copy.deepcopy(load_binding())
    binding["rules"]["rule:connector.from-not-provide"] = {
        "module": "swcraft_tools.validator.connectors",
        "callable": "check_connector_consistency",
    }
    issues = [observation for observation in _observed() if observation.kind == ISSUE]
    failures = minting_failures(load_contract(), binding, issues)
    assert any(failure.startswith("connector.from-not-provide ") for failure in failures)


def test_unknown_keys_applies_to_names_exactly_the_open_layers_in_order() -> None:
    assert unknown_key_scope_failures(load_contract(), current_registry()) == []


def _with_unknown_key_applies_to(layers: list[str]) -> dict[str, Any]:
    contract = copy.deepcopy(load_contract())
    unknown_key_rule(contract)["appliesTo"] = [f"layer:{layer}" for layer in layers]
    return contract


def test_a_contract_naming_a_closed_layer_fails_the_scope_gate() -> None:
    named = {*unknown_key_applies_to(load_contract()), "base_types"}
    contract = _with_unknown_key_applies_to([layer for layer in current_registry().layer_names if layer in named])
    assert unknown_key_scope_failures(contract, current_registry()) == [("base_types", NAMED_NOT_OPEN)]


def test_a_contract_naming_the_open_layers_out_of_order_fails_the_scope_gate() -> None:
    contract = _with_unknown_key_applies_to(list(reversed(unknown_key_applies_to(load_contract()))))
    assert unknown_key_scope_failures(contract, current_registry()) == [(None, ORDER)]


def test_a_closed_kind_opened_without_the_contract_following_fails_the_scope_gate_and_the_scan() -> None:
    """The copy's loader really takes the key, and then both gates name the layer it opened."""
    opened = opened_registry("base_type")
    base_type_with_a_stray_key()  # raises unless the copy's loader takes the key
    assert "base_types" not in production_registry().open_layer_names
    assert "base_types" in opened.open_layer_names
    assert unknown_key_scope_failures(load_contract(), opened) == [("base_types", OPEN_NOT_NAMED)]
    observed = emission_layers(open_layers=frozenset(opened.open_layer_names))
    failures = cross_element_layer_failures(load_contract(), observed)
    assert [failure for failure in failures if "model.unknown-key" in failure and "base_types" in failure]
    assert cross_element_layer_failures(load_contract(), emission_layers()) == []


def test_opened_registry_refuses_a_member_only_kind() -> None:
    member = next(kind.kind for kind in production_registry().kinds.values() if kind.member_only)
    with pytest.raises(ValueError, match=member):
        opened_registry(member)


# --- the recorder, on synthetic records ---

_PROBE = "probe_records"

_SOURCE = """
import dataclasses
from swcraft_tools.diagnostics import Subject
from swcraft_tools.resource_analysis import Finding
from swcraft_tools.validator.results import CompatibilityResult, ConsistencyIssue

TABLE = {"missing_budget": "hardware.missing-budget"}


def wrap(*records):
    return records


def nested():
    return wrap(
        ConsistencyIssue(
            rule="probe.issue",
            message=CompatibilityResult(False, reason="r", rule="probe.result").reason,
            subjects=(Subject("swc", "A"),),
        ),
        Finding(severity="error", code="missing_budget", message="m"),
    )


def replaced():
    issue = ConsistencyIssue(rule="probe.issue", message="m", subjects=(Subject("swc", "A"),))
    return dataclasses.replace(issue, message="n")


def relayed(name):
    result = CompatibilityResult(False, reason=f"{name} is refused", rule="probe.result")
    issue = ConsistencyIssue(rule=result.rule, message=result.reason, subjects=(Subject("connectors", name),))
    finding = Finding(severity="error", code="missing_budget", message="m", subjects=(Subject("tasks", name),))
    budget = ConsistencyIssue(rule=TABLE[finding.code], message=finding.message, subjects=finding.subjects)
    return issue, budget


def twice(names):
    issue = None
    for name in names:
        issue = ConsistencyIssue(rule="probe.issue", message=f"{name} twice", subjects=(Subject("swc", name),))
    return issue


def unproved():
    result = CompatibilityResult(False, reason="", rule="probe.result")
    empty = ConsistencyIssue(rule="probe.result", message=result.reason, subjects=(Subject("swc", "A"),))
    shared = CompatibilityResult(False, reason="shared", rule="probe.result")
    interned = ConsistencyIssue(rule="probe.result", message=shared.reason, subjects=(Subject("swc", "A"),))
    finding = Finding(severity="error", code="missing_budget", message="m")
    bare = ConsistencyIssue(rule="hardware.missing-budget", message="m", subjects=finding.subjects)
    return empty, interned, bare


def literal_result():
    return CompatibilityResult(False, reason="some literal text", rule="probe.literal")


def literal_issue():
    return ConsistencyIssue(rule="probe.literal", message="some literal text", subjects=(Subject("swc", "A"),))


HELD = {"text": "some held text"}
LISTED = ["some listed text"]


class Texts:
    NESTED = {"texts": ("some class text",)}


def held_result(text):
    return CompatibilityResult(False, reason=text, rule="probe.held")


def held_issue(text):
    return ConsistencyIssue(rule="probe.held", message=text, subjects=(Subject("swc", "A"),))


def helper(rule, name):
    return ConsistencyIssue(rule=rule, message=name, subjects=(Subject("swc", name),))


def decided(name):
    return helper("probe.decided", name)
"""


@pytest.fixture
def probe() -> Iterator[types.ModuleType]:
    module = types.ModuleType(_PROBE)
    exec(compile(_SOURCE, f"<{_PROBE}>", "exec"), vars(module))
    sys.modules[_PROBE] = module
    yield module
    del sys.modules[_PROBE]


def _recorder(module: types.ModuleType) -> Recorder:
    index = index_module(ast.parse(_SOURCE), vars(module))
    return Recorder({"missing_budget": "hardware.missing-budget"}, prefixes=(_PROBE,), index=lambda _name: index)


def _calls(name: str) -> list[tuple[str, int, int]]:
    """Return the call nodes of the recorded classes inside the probe's function *name*, in source order."""
    function = next(node for node in ast.parse(_SOURCE).body if isinstance(node, ast.FunctionDef) and node.name == name)
    found = [
        (node.func.id, node.lineno, node.col_offset)
        for node in ast.walk(function)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in rule_witnesses.RECORDED
    ]
    return sorted(found, key=lambda each: each[1:])


def test_each_construction_maps_to_the_call_node_of_its_own_class(probe: types.ModuleType) -> None:
    """The result built inside the issue's arguments maps to its own node, not to the enclosing issue."""
    with _recorder(probe) as recorder:
        probe.nested()
    observed = {(each.kind, *each.call_site[1:]) for each in recorder.observations}
    assert observed == set(_calls("nested"))
    assert {each.kind for each in recorder.observations} == {ISSUE, RESULT, FINDING}


def test_a_construction_in_no_call_node_of_its_class_is_refused(probe: types.ModuleType) -> None:
    with _recorder(probe) as recorder:
        probe.replaced()
    assert len(recorder.observations) == 1
    assert len(recorder.refusals) == 1


def test_both_relay_shapes_are_established_by_identity(probe: types.ModuleType) -> None:
    with _recorder(probe) as recorder:
        probe.relayed("A")
    result, issue, finding, budget = recorder.observations
    assert issue.relay_of is result
    assert issue.minter is result.minter
    assert issue.scan_site == issue.call_site
    assert budget.relay_of is finding
    assert budget.scan_site == finding.call_site
    assert budget.layers == frozenset({"tasks"})


def test_two_independent_constructions_of_one_rule_are_two_minting_events(probe: types.ModuleType) -> None:
    """The loop leaves the first record in a local while the second is built; neither relays the other."""
    with _recorder(probe) as recorder:
        probe.twice(["A", "B"])
    first, second = recorder.observations
    assert first.relay_of is None
    assert second.relay_of is None
    assert first.minter is second.minter is probe.twice.__code__


def test_an_empty_or_interned_value_never_proves_a_relay(probe: types.ModuleType) -> None:
    with _recorder(probe) as recorder:
        probe.unproved()
    assert [each.relay_of for each in recorder.observations if each.kind == ISSUE] == [None, None, None]


def test_a_rule_passed_down_as_a_parameter_is_minted_by_the_caller(probe: types.ModuleType) -> None:
    with _recorder(probe) as recorder:
        probe.decided("A")
    (observation,) = recorder.observations
    assert observation.minter is probe.decided.__code__


def test_one_literal_in_two_independent_functions_proves_no_relay(probe: types.ModuleType) -> None:
    """The compiler shares the equal constant between the two functions, and each is still its own minter."""
    assert probe.literal_result().reason is probe.literal_issue().message
    with _recorder(probe) as recorder:
        probe.literal_result()
        probe.literal_issue()
    result, issue = recorder.observations
    assert issue.relay_of is None
    assert (result.minter, issue.minter) == (probe.literal_result.__code__, probe.literal_issue.__code__)


@pytest.mark.parametrize(
    "held",
    [
        pytest.param(lambda probe: probe.HELD["text"], id="dict"),
        pytest.param(lambda probe: probe.LISTED[0], id="list"),
        pytest.param(lambda probe: probe.Texts.NESTED["texts"][0], id="class-attribute"),
    ],
)
def test_one_literal_held_in_a_module_container_proves_no_relay(
    probe: types.ModuleType, held: Callable[[types.ModuleType], str]
) -> None:
    """Two constructors reading one stored literal are each their own minter, wherever the module holds it."""
    with _recorder(probe) as recorder:
        probe.held_result(held(probe))
        probe.held_issue(held(probe))
    result, issue = recorder.observations
    assert issue.relay_of is None
    assert (result.minter, issue.minter) == (probe.held_result.__code__, probe.held_issue.__code__)
