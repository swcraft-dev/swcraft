"""The model contract's rule vocabulary and its bindings, ``appliesTo`` and the runnable's access lists."""

from __future__ import annotations

import ast
import copy
import importlib
import inspect
import re
from collections.abc import Callable
from typing import Any

import pytest
import validator_package
from emission_scan import Scopes, cross_element_layer_failures, emission_layers, emission_modules
from model_contract_fixtures import (
    bound_classes,
    contract_field_decls,
    contract_kind_names,
    load_binding,
    load_contract,
    meta_schema_validator,
    rules_of,
    shipped_contract,
    structural_projection,
    validation_messages,
)
from pydantic import BaseModel, model_validator
from swcraft_tools import schema, validator
from swcraft_tools.validator.connectors import _UNRESOLVED_ENDPOINT_RULES
from swcraft_tools.validator.hardware import _RESOURCE_FINDING_RULES

# ---------------------------------------------------------------------------
# The rule vocabulary and its bindings
# ---------------------------------------------------------------------------
#
# Three families, three oracles, and one rule: **the contract adopts a
# vocabulary, it never mints a parallel one**.
#
# - `cross-element` is `validator.CONSISTENCY_RULES`, adopted verbatim with one
#   `rule:` prefix in front of each key, held equal in both directions.
# - `element-local` is one identifier per `@field_validator` /
#   `@model_validator` in `schema.py`, minted here, so a validator added in
#   Python without a contract identifier fails.
# - `schema-config` is a `model_config` key with validation meaning, or a
#   validator defined on the base class every element inherits. Its `appliesTo`
#   is **derived** from the structural projection and compared both ways,
#   because a hand-written list of fields would go stale.
#
# The binding is checked for **honesty**, not merely for presence. Some
# cross-element rules are not produced by a `ConsistencyResult` entry point at
# all — the `connector.*` compatibility rules are minted by
# `check_connector_compatibility`, and the budget rules are table rows keyed by
# a `resource_analysis` finding code — so a gate over the function inventory
# would miss them or force a false binding. What is asserted instead is that
# the named callable's code holds the rule identifier as a string constant,
# read from its syntax tree.

#: `model_config` keys that carry no validation meaning, with the reason each
#: is exempt. Empty today. A named list rather than a branch, so the next key
#: added to that config fails until someone records which side it falls on.
MODEL_CONFIG_WITHOUT_VALIDATION_MEANING: dict[str, str] = {}

#: `number` as a whole word anywhere in a projected type name, so the predicate
#: reaches a float inside a collection as well as a scalar one: Pydantic applies
#: `allow_inf_nan=False` to every float it parses, `list[float]` members
#: included. The word boundary keeps `map[string, integer]` and the like out.
_NUMBER_IN_TYPE = re.compile(r"\bnumber\b")

#: `configKey` -> the projection predicate that derives the field set the key
#: governs: `allow_inf_nan` governs every projected field whose type holds `number`.
CONFIG_GOVERNED_FIELDS: dict[str, Callable[[Any], bool]] = {
    "allow_inf_nan": lambda projection: _NUMBER_IN_TYPE.search(projection.type) is not None,
}

#: `number` or `integer` as a whole word in a projected type name: a number place,
#: scalar or inside a collection. A type that also admits `boolean` projects as
#: neither word alone and is left out.
_NUMBER_PLACE_IN_TYPE = re.compile(r"\b(?:number|integer)\b")

#: A base-class validator's name -> the projection predicate that derives the
#: field set it governs: `a_bool_is_not_a_number` governs every number place.
VALIDATOR_GOVERNED_FIELDS: dict[str, Callable[[Any], bool]] = {
    "a_bool_is_not_a_number": lambda projection: _NUMBER_PLACE_IN_TYPE.search(projection.type) is not None,
}


def _entry_identifiers(contract: dict[str, Any]) -> set[str]:
    """Every layer, kind and field identifier the contract declares."""
    entries: set[str] = set()
    for layer in contract["layers"]:
        entries.add(layer["id"])
        for kind in layer["kinds"]:
            entries.add(kind["id"])
            entries.update(field["id"] for field in kind["fields"])
    return entries


# --- the vocabulary-equality gate -------------------------------------------


def _validator_key(identifier: str) -> str:
    """A rule *identifier* with exactly one required `rule:` stripped: the validator's key.

    Not `removeprefix`, which would let an unprefixed identifier compare equal.
    A doubled `rule:rule:` survives into the comparison and fails there. Every
    comparison of a contract identifier with a validator key here goes through
    this.
    """
    assert identifier.startswith("rule:"), identifier
    return identifier[len("rule:") :]


def cross_element_keys(contract: dict[str, Any]) -> list[str]:
    """The cross-element rule identifiers as validator keys (:func:`_validator_key`)."""
    return [_validator_key(rule["id"]) for rule in rules_of(contract, "cross-element")]


def test_the_cross_element_vocabulary_is_the_validators_own() -> None:
    """The contract's cross-element rules are `CONSISTENCY_RULES`, exactly, in both directions."""
    declared = cross_element_keys(load_contract())
    assert len(declared) == len(set(declared)), "a cross-element identifier is declared twice"
    assert set(declared) == set(validator.CONSISTENCY_RULES), (
        f"only in the contract: {sorted(set(declared) - set(validator.CONSISTENCY_RULES))}; "
        f"only in the validator: {sorted(set(validator.CONSISTENCY_RULES) - set(declared))}"
    )


def test_the_cross_element_count_is_the_validators_own() -> None:
    """Stated as the validator's own length, never as a remembered figure."""
    assert len(cross_element_keys(load_contract())) == len(validator.CONSISTENCY_RULES)


def test_every_cross_element_summary_is_the_validators_description() -> None:
    """Every cross-element summary is the validator's description verbatim, not a paraphrase."""
    mismatched = [
        rule["id"]
        for rule in rules_of(load_contract(), "cross-element")
        if rule["summary"] != validator.CONSISTENCY_RULES[rule["id"][len("rule:") :]]
    ]
    assert mismatched == []


def _rename_a_cross_element_rule(contract: dict[str, Any]) -> None:
    contract["rules"][0]["id"] = "rule:cross-layer.swc-without-any-requirement-link"


def _drop_a_cross_element_rule(contract: dict[str, Any]) -> None:
    contract["rules"].remove(rules_of(contract, "cross-element")[0])


def _invent_a_cross_element_rule(contract: dict[str, Any]) -> None:
    contract["rules"].append(
        {
            "id": "rule:connector.endpoint-unreachable",
            "family": "cross-element",
            "appliesTo": ["layer:connectors"],
            "summary": "A rule no validator has.",
        }
    )


def _double_the_rule_prefix(contract: dict[str, Any]) -> None:
    contract["rules"][0]["id"] = "rule:rule:trace.link-unknown-requirement"


VOCABULARY_PERTURBATIONS: tuple[tuple[str, Callable[[dict[str, Any]], None]], ...] = (
    ("a renamed rule", _rename_a_cross_element_rule),
    ("a dropped rule", _drop_a_cross_element_rule),
    ("a rule the validator does not have", _invent_a_cross_element_rule),
    ("a doubled `rule:` prefix", _double_the_rule_prefix),
)


@pytest.mark.parametrize(
    ("case", "perturb"),
    VOCABULARY_PERTURBATIONS,
    ids=[case for case, _ in VOCABULARY_PERTURBATIONS],
)
def test_a_perturbed_vocabulary_fails_the_equality_gate(
    case: str,
    perturb: Callable[[dict[str, Any]], None],
) -> None:
    contract = shipped_contract()
    perturb(contract)
    assert set(cross_element_keys(contract)) != set(validator.CONSISTENCY_RULES), case


def test_an_unprefixed_rule_identifier_is_refused_rather_than_stripped() -> None:
    """An unprefixed rule identifier is refused, so the prefix cannot become optional."""
    contract = shipped_contract()
    contract["rules"][0]["id"] = "trace.link-unknown-requirement"
    with pytest.raises(AssertionError):
        cross_element_keys(contract)


# --- the severity a rule declares --------------------------------------------

#: The rule the perturbations below move, chosen by identifier rather than by
#: position: a perturbation on `rules[0]` would go inert the day that rule
#: really became a warning.
_PERTURBED_SEVERITY_RULE = "rule:connector.duplicate-name"


def _rule_by_id(contract: dict[str, Any], identifier: str) -> dict[str, Any]:
    matches = [rule for rule in contract["rules"] if rule["id"] == identifier]
    assert len(matches) == 1, identifier
    return matches[0]


def warning_rule_keys(contract: dict[str, Any]) -> list[str]:
    """The identifiers declaring `severity: "warning"`, of any family, as validator keys (:func:`_validator_key`)."""
    return [_validator_key(rule["id"]) for rule in contract["rules"] if rule.get("severity") == "warning"]


def severity_failures(contract: dict[str, Any], warning_rules: frozenset[str]) -> list[str]:
    """Every rule the contract and `validator.WARNING_RULES` disagree about, in both directions, naming the side."""
    declared = set(warning_rule_keys(contract))
    failures = [
        f"{rule}: declared `severity: warning` in the contract, absent from validator.WARNING_RULES"
        for rule in sorted(declared - warning_rules)
    ]
    failures.extend(
        f"{rule}: in validator.WARNING_RULES, not declared `severity: warning` in the contract"
        for rule in sorted(warning_rules - declared)
    )
    return failures


def test_the_warning_rules_are_the_contracts_own() -> None:
    """`validator.WARNING_RULES` equals the contract's `severity: warning` rules, both directions.

    The contract is normative; the perturbations below prove the gate is not inert.
    """
    assert severity_failures(load_contract(), validator.WARNING_RULES) == []


#: A removed rule: an architecture element that satisfies no requirement is no
#: finding. Only the requirement's direction, ``trace.requirement-unallocated``,
#: stays checked.
_RETIRED_SWC_LINK_RULE = "cross-layer.swc-without-requirement-link"


def test_the_retired_swc_link_rule_is_declared_nowhere() -> None:
    """The removed identifier is in neither the contract, the binding nor the validator's two tables.

    **What this does not reach:** prose naming the rule as current behaviour.
    """
    contract_ids = {rule["id"] for rule in load_contract()["rules"]}
    assert f"rule:{_RETIRED_SWC_LINK_RULE}" not in contract_ids
    assert f"rule:{_RETIRED_SWC_LINK_RULE}" not in load_binding()["rules"]
    assert _RETIRED_SWC_LINK_RULE not in validator.CONSISTENCY_RULES
    assert _RETIRED_SWC_LINK_RULE not in validator.WARNING_RULES


def test_a_warning_declared_in_the_contract_alone_is_caught() -> None:
    contract = shipped_contract()
    _rule_by_id(contract, _PERTURBED_SEVERITY_RULE)["severity"] = "warning"

    failures = severity_failures(contract, validator.WARNING_RULES)

    assert failures == [
        "connector.duplicate-name: declared `severity: warning` in the contract, absent from validator.WARNING_RULES"
    ]


def test_a_warning_in_the_python_set_alone_is_caught() -> None:
    perturbed = validator.WARNING_RULES | {"connector.duplicate-name"}

    failures = severity_failures(load_contract(), perturbed)

    assert failures == [
        "connector.duplicate-name: in validator.WARNING_RULES, not declared `severity: warning` in the contract"
    ]


def test_every_warning_rule_names_a_declared_rule() -> None:
    """A member of the set that no check can emit would be a class with no finding."""
    assert validator.WARNING_RULES <= set(validator.CONSISTENCY_RULES)


#: The rule groups whose composed check a surface reads the error half of alone
#: (`issues` / `records`, never `.warnings`): the MCP
#: `check_connector_consistency` tool (`connector.*`) and the two
#: `resource_report` surfaces (`cli/read_commands.py`, `server.py`) reading
#: `check_hardware_topology(...).records` (`hardware.*`). A warning rule of
#: either group would be a finding those surfaces drop. The group is the rule
#: key before its first `.`, not a call graph: every rule the two checks mint
#: carries its group's prefix.
_GROUPS_READ_ERROR_HALF_ONLY = ("connector", "hardware")


def _rules_of_the_error_half_only_consumers(contract: dict[str, Any]) -> set[str]:
    keys = (_validator_key(rule["id"]) for rule in contract["rules"])
    return {key for key in keys if key.partition(".")[0] in _GROUPS_READ_ERROR_HALF_ONLY}


def test_no_warning_rule_belongs_to_a_family_a_consumer_reads_the_error_half_of_alone() -> None:
    """The gate behind the connector tool's docstring and the report's `records` read."""
    read_as_errors_only = _rules_of_the_error_half_only_consumers(load_contract())
    assert len(read_as_errors_only) > 1, "the two groups went empty; the gate reads nothing"
    assert validator.WARNING_RULES.isdisjoint(read_as_errors_only), sorted(
        validator.WARNING_RULES & read_as_errors_only
    )


def test_a_warning_rule_in_such_a_family_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    perturbed = validator.WARNING_RULES | {_validator_key(_PERTURBED_SEVERITY_RULE)}
    validator_package.patch_everywhere(monkeypatch, "WARNING_RULES", perturbed)

    with pytest.raises(AssertionError):
        test_no_warning_rule_belongs_to_a_family_a_consumer_reads_the_error_half_of_alone()


def test_the_meta_schema_admits_the_warning_value() -> None:
    contract = shipped_contract()
    _rule_by_id(contract, _PERTURBED_SEVERITY_RULE)["severity"] = "warning"

    assert validation_messages(meta_schema_validator(), contract) == []


def test_the_meta_schema_refuses_a_spelled_error_severity() -> None:
    """Absent means error: a spelled `severity: error` fails the meta-schema rather than restating the default."""
    contract = shipped_contract()
    _rule_by_id(contract, _PERTURBED_SEVERITY_RULE)["severity"] = "error"

    messages = validation_messages(meta_schema_validator(), contract)

    assert len(messages) == 1
    assert messages[0].endswith("/severity: 'error' is not one of ['warning']"), messages


# --- every rule resolves, and every identifier is unique ---------------------


def rule_resolution_failures(contract: dict[str, Any], binding: dict[str, Any]) -> list[str]:
    """Every declared rule resolves through the binding to something real.

    Deliberately NOT "names a `ConsistencyResult` function": some rules
    legitimately do not, and that assertion is only satisfiable by a false
    binding. What is resolved is the form the binding used — a module-level
    callable, a validator method on a bound class, a `model_config` key, or a
    row of a declared table.
    """
    failures: list[str] = []
    for rule in contract["rules"]:
        rule_id = rule["id"]
        bound = binding["rules"].get(rule_id)
        if bound is None:
            failures.append(f"{rule_id}: declared with no binding")
            continue
        if "callable" in bound:
            module = importlib.import_module(bound["module"])
            owner = getattr(module, bound["callable"], None)
            if not callable(owner):
                failures.append(f"{rule_id}: {bound['module']}.{bound['callable']} is not an importable callable")
        elif "method" in bound:
            kind_binding = binding["kinds"].get(bound["kind"])
            if kind_binding is None:
                failures.append(f"{rule_id}: bound to the undeclared kind {bound['kind']}")
                continue
            model_class = getattr(importlib.import_module(kind_binding["module"]), kind_binding["class"])
            decorators = model_class.__pydantic_decorators__
            if (
                bound["method"] not in decorators.field_validators
                and bound["method"] not in decorators.model_validators
            ):
                failures.append(f"{rule_id}: {kind_binding['class']}.{bound['method']} is not a validator")
        elif "configKey" in bound or "validator" in bound:
            failures.extend(_class_binding_failures(rule_id, bound))
        else:
            module = importlib.import_module(bound["module"])
            table = getattr(module, bound["table"], None)
            if table is None:
                failures.append(f"{rule_id}: {bound['module']}.{bound['table']} does not exist")
            elif bound["key"] not in table:
                failures.append(f"{rule_id}: {bound['table']} has no row {bound['key']!r}")
    return failures


def _class_binding_failures(rule_id: str, bound: dict[str, Any]) -> list[str]:
    """Resolve a binding that names a class: its `model_config` key, or a validator it defines."""
    model_class = getattr(importlib.import_module(bound["module"]), bound["class"], None)
    if model_class is None:
        return [f"{rule_id}: {bound['module']}.{bound['class']} does not exist"]
    if "configKey" in bound:
        if bound["configKey"] not in model_class.model_config:
            return [f"{rule_id}: {bound['class']}.model_config has no key {bound['configKey']!r}"]
        return []
    if _definer_of(model_class, bound["validator"]) != bound["class"]:
        return [f"{rule_id}: {bound['class']}.{bound['validator']} is not a validator defined on that class"]
    return []


def class_bound_validators(binding: dict[str, Any]) -> set[tuple[str, str]]:
    """`(class name, method name)` of every validator a `{module, class, validator}` binding names."""
    return {(bound["class"], bound["validator"]) for bound in binding["rules"].values() if "validator" in bound}


def test_every_declared_rule_resolves_through_the_binding() -> None:
    assert rule_resolution_failures(load_contract(), load_binding()) == []


def test_every_rule_identifier_is_declared_once() -> None:
    """No rule identifier is declared twice; `rules` is an array, unlike `binding.json`'s map."""
    identifiers = [rule["id"] for rule in load_contract()["rules"]]
    duplicated = sorted({identifier for identifier in identifiers if identifiers.count(identifier) > 1})
    assert duplicated == []


def test_the_rule_inventory_is_the_three_families_and_nothing_else() -> None:
    """Three families, each counted from its own oracle and never from a figure."""
    contract = load_contract()
    base_validators = class_bound_validators(load_binding())
    assert len(rules_of(contract, "cross-element")) == len(validator.CONSISTENCY_RULES)
    assert len(rules_of(contract, "element-local")) + len(base_validators) == len(_schema_validator_definitions())
    assert len(rules_of(contract, "schema-config")) == len(model_element_config_keys()) - len(
        MODEL_CONFIG_WITHOUT_VALIDATION_MEANING
    ) + len(base_validators)
    assert len(contract["rules"]) == sum(
        len(rules_of(contract, family)) for family in ("cross-element", "element-local", "schema-config")
    )


def _drop_a_rule_binding(binding: dict[str, Any]) -> None:
    del binding["rules"]["rule:trace.link-unknown-requirement"]


def _bind_a_rule_to_an_absent_callable(binding: dict[str, Any]) -> None:
    binding["rules"]["rule:trace.link-unknown-requirement"]["callable"] = "check_nothing_at_all"


def _bind_a_validator_to_an_undeclared_kind(binding: dict[str, Any]) -> None:
    binding["rules"]["rule:tasks.task.partition.not-blank"]["kind"] = "kind:tasks.gadget"


def _bind_a_rule_to_a_method_that_is_not_a_validator(binding: dict[str, Any]) -> None:
    binding["rules"]["rule:tasks.task.partition.not-blank"]["method"] = "model_dump"


def _bind_a_config_rule_to_an_absent_class(binding: dict[str, Any]) -> None:
    binding["rules"]["rule:model.float-finite"]["class"] = "NoSuchElement"


def _bind_a_config_rule_to_an_absent_key(binding: dict[str, Any]) -> None:
    binding["rules"]["rule:model.float-finite"]["configKey"] = "str_max_length"


def _bind_a_validator_rule_to_a_class_that_only_inherits_it(binding: dict[str, Any]) -> None:
    binding["rules"]["rule:model.number-not-bool"]["class"] = "Task"


def _bind_a_validator_rule_to_a_method_that_is_not_a_validator(binding: dict[str, Any]) -> None:
    binding["rules"]["rule:model.number-not-bool"]["validator"] = "model_dump"


def _bind_a_rule_to_an_absent_table(binding: dict[str, Any]) -> None:
    binding["rules"]["rule:hardware.missing-budget"]["table"] = "_NO_SUCH_TABLE"


def _bind_a_rule_to_an_absent_table_row(binding: dict[str, Any]) -> None:
    binding["rules"]["rule:hardware.missing-budget"]["key"] = "no_such_finding"


#: One perturbed binding per resolution branch, named by the binding form it exercises.
RULE_RESOLUTION_PERTURBATIONS: tuple[tuple[str, str, Callable[[dict[str, Any]], None], str], ...] = (
    (
        "absent",
        "a declared rule with no binding row",
        _drop_a_rule_binding,
        "declared with no binding",
    ),
    (
        "callable",
        "a callable the module does not export",
        _bind_a_rule_to_an_absent_callable,
        "is not an importable callable",
    ),
    (
        "method",
        "a validator bound to an undeclared kind",
        _bind_a_validator_to_an_undeclared_kind,
        "bound to the undeclared kind kind:tasks.gadget",
    ),
    (
        "method",
        "a method that is not a validator",
        _bind_a_rule_to_a_method_that_is_not_a_validator,
        "Task.model_dump is not a validator",
    ),
    (
        "configKey",
        "a class the module does not define",
        _bind_a_config_rule_to_an_absent_class,
        "swcraft_tools.schema.NoSuchElement does not exist",
    ),
    (
        "configKey",
        "a key the class does not configure",
        _bind_a_config_rule_to_an_absent_key,
        "model_config has no key 'str_max_length'",
    ),
    (
        "validator",
        "a class that inherits the validator rather than defining it",
        _bind_a_validator_rule_to_a_class_that_only_inherits_it,
        "Task.a_bool_is_not_a_number is not a validator defined on that class",
    ),
    (
        "validator",
        "a method that is not a validator",
        _bind_a_validator_rule_to_a_method_that_is_not_a_validator,
        "ModelElement.model_dump is not a validator defined on that class",
    ),
    (
        "table",
        "a table the module does not define",
        _bind_a_rule_to_an_absent_table,
        "swcraft_tools.validator.hardware._NO_SUCH_TABLE does not exist",
    ),
    (
        "table",
        "a row the table does not hold",
        _bind_a_rule_to_an_absent_table_row,
        "_RESOURCE_FINDING_RULES has no row 'no_such_finding'",
    ),
)


@pytest.mark.parametrize(
    ("form", "case", "perturb", "expected"),
    RULE_RESOLUTION_PERTURBATIONS,
    ids=[f"{form}: {case}" for form, case, _, _ in RULE_RESOLUTION_PERTURBATIONS],
)
def test_a_rule_that_does_not_resolve_is_caught(
    form: str,
    case: str,
    perturb: Callable[[dict[str, Any]], None],
    expected: str,
) -> None:
    """Every resolution branch bites against the shipped artifacts."""
    binding = copy.deepcopy(load_binding())
    perturb(binding)
    failures = rule_resolution_failures(load_contract(), binding)
    assert any(expected in failure for failure in failures), (form, case, failures)


# --- the honesty check ------------------------------------------------------


def rule_key_constants(source: str) -> frozenset[str]:
    """Return the string constants the code in ``source`` holds, docstrings and f-strings excluded.

    ``source`` is a callable's text as ``inspect.getsource`` returns it; an indented one is parsed as the body of
    a suite, never dedented, so every literal keeps the value the file gives it. The whole tree counts: nested
    definitions, lambdas, decorators, defaults and annotations. A constant is matched by value, so ``'x.y'`` and
    ``"x." "y"`` are the same constant as ``"x.y"``.
    """
    tree = ast.parse("if True:\n" + source if source[:1] in " \t" else source)
    excluded: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            excluded.update(id(inner) for inner in ast.walk(node))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                excluded.add(id(first.value))
    return frozenset(
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in excluded
    )


def binding_honesty_failures(contract: dict[str, Any], binding: dict[str, Any]) -> list[str]:
    """Return a failure per rule whose bound callable or table row does not name it.

    A callable binding requires the bare `CONSISTENCY_RULES` key, without its
    `rule:` prefix, among the string constants of the callable's code
    (`rule_key_constants`). A table binding requires the row it names to hold the
    key. `method`, `configKey` and `validator` bindings are not checked here.
    """
    failures: list[str] = []
    for rule in contract["rules"]:
        rule_id = rule["id"]
        key = rule_id[len("rule:") :]
        bound = binding["rules"].get(rule_id)
        if bound is None or ("callable" not in bound and "table" not in bound):
            # Resolved by `rule_resolution_failures` instead.
            continue
        if "callable" in bound:
            owner = getattr(importlib.import_module(bound["module"]), bound["callable"])
            if key not in rule_key_constants(inspect.getsource(owner)):
                failures.append(f"{rule_id}: {bound['callable']} holds no string constant equal to the rule identifier")
        else:
            table = getattr(importlib.import_module(bound["module"]), bound["table"])
            if table.get(bound["key"]) != key:
                failures.append(f"{rule_id}: {bound['table']}[{bound['key']!r}] is not this rule")
    return failures


def test_every_bound_callable_really_mints_its_rule() -> None:
    assert binding_honesty_failures(load_contract(), load_binding()) == []


def test_the_three_cases_the_honesty_check_exists_for_are_bound_where_they_are_minted() -> None:
    """The rules minted outside a composing entry point are bound where they are minted, by name.

    Each would read plausibly if bound to the composing entry point; pinned by
    name so a flattened binding fails here with the reason attached.
    """
    rules = load_binding()["rules"]
    for connector_rule in ("from-not-provide", "to-not-require", "interface-mismatch"):
        assert rules[f"rule:connector.{connector_rule}"] == {
            "module": "swcraft_tools.validator.connectors",
            "callable": "check_connector_compatibility",
        }, "minted by check_connector_compatibility, which is not one of the ten entry points"
    assert rules["rule:trace.link-unknown-requirement"] == {
        "module": "swcraft_tools.validator.composer",
        "callable": "_unknown_requirement_link",
    }, "emitted by the composer's own module, in the function its check 1 calls per member"
    assert "_unknown_requirement_link" in validator_package.reached_functions(
        validator_package.defining_module("check_cross_layer_consistency"), "check_cross_layer_consistency"
    )
    # Selected on the binding SHAPE, never on an identifier prefix: the budget
    # rules share `rule:hardware.*` with the topology rules, which are bound by
    # `callable` and hold no `table`.
    #
    # Two tables: `check_connector_consistency` picks an unresolvable endpoint's
    # rule out of `_UNRESOLVED_ENDPOINT_RULES`, and `check_resource_budgets` a
    # budget rule out of `_RESOURCE_FINDING_RULES`, so their sources name the
    # table and not the identifiers. Each table's row count is read from the
    # table itself.
    by_table: dict[str, list[str]] = {}
    for rule, bound in rules.items():
        if "table" in bound:
            by_table.setdefault(bound["table"], []).append(rule)
    assert set(by_table) == {"_RESOURCE_FINDING_RULES", "_UNRESOLVED_ENDPOINT_RULES"}, sorted(by_table)
    assert len(by_table["_RESOURCE_FINDING_RULES"]) == len(_RESOURCE_FINDING_RULES)
    assert len(by_table["_UNRESOLVED_ENDPOINT_RULES"]) == len(_UNRESOLVED_ENDPOINT_RULES)
    for table_name, table_rules in by_table.items():
        for rule_id in table_rules:
            table = getattr(importlib.import_module(rules[rule_id]["module"]), table_name)
            assert table[rules[rule_id]["key"]] == rule_id[len("rule:") :]


def test_a_rule_bound_to_a_composing_entry_point_is_caught() -> None:
    """A rule bound to the composing entry point that only re-raises it fails the honesty check.

    `check_connector_consistency` re-raises the compatibility rules through

    `result.rule` (validator/connectors.py::check_connector_consistency) and never names one, so binding a rule to
    it names a callable whose code holds no constant naming the rule.
    """
    contract = load_contract()
    binding = copy.deepcopy(load_binding())
    binding["rules"]["rule:connector.from-not-provide"] = {
        "module": "swcraft_tools.validator.connectors",
        "callable": "check_connector_consistency",
    }
    failures = binding_honesty_failures(contract, binding)
    assert any("rule:connector.from-not-provide" in failure for failure in failures)


def test_a_resource_rule_bound_to_the_wrong_table_row_is_caught() -> None:
    contract = load_contract()
    binding = copy.deepcopy(load_binding())
    binding["rules"]["rule:hardware.missing-budget"]["key"] = "threshold_breach"
    failures = binding_honesty_failures(contract, binding)
    assert any("rule:hardware.missing-budget" in failure for failure in failures)


def test_a_resource_rule_bound_to_the_budget_check_is_caught() -> None:
    """The other half of the same fiction: `check_resource_budgets`' code holds none of them as a constant."""
    contract = load_contract()
    binding = copy.deepcopy(load_binding())
    binding["rules"]["rule:hardware.threshold-breach"] = {
        "module": "swcraft_tools.validator.hardware",
        "callable": "check_resource_budgets",
    }
    failures = binding_honesty_failures(contract, binding)
    assert any("rule:hardware.threshold-breach" in failure for failure in failures)


def _continued_literal_owner() -> Callable[[], str]:
    # The literal continues onto a line as indented as the nested `def`, less than its body: its value starts with
    # four spaces, and only a dedented reading of the source would see the bare key.
    def nested() -> str:
        return "\
    x.y"

    return nested


#: (the source, whether the reading holds the key ``x.y``), one case per kind the honesty check judges.
RULE_KEY_CASES = [
    pytest.param('def f():\n    return "a.b"\n', False, id="no-key"),
    pytest.param('def f():\n    return "rule:x.y"\n', False, id="prefixed"),
    pytest.param('def f():\n    return "x.y-more"\n', False, id="longer"),
    pytest.param('def f():\n    return "see x.y"\n', False, id="quoted-in-longer"),
    pytest.param('def f(p):\n    return f"{p}x.y"\n', False, id="f-string-literal-part"),
    pytest.param("def f(d):\n    return f\"{d['x.y']}\"\n", False, id="f-string-braces-single-quoted"),
    pytest.param(inspect.getsource(_continued_literal_owner()), False, id="continued-literal-not-dedented"),
    pytest.param('def f():\n    return "x.y"\n', True, id="code-constant"),
    pytest.param('    def f(self):\n        return "x.y"\n', True, id="indented-method"),
    pytest.param('def f():\n    def g():\n        return "x.y"\n    return g\n', True, id="nested-function"),
    pytest.param('def f():\n    return lambda: "x.y"\n', True, id="lambda"),
    pytest.param('def f(rule="x.y"):\n    return rule\n', True, id="default"),
    pytest.param('@mark("x.y")\ndef f():\n    pass\n', True, id="decorator-argument"),
    pytest.param('def f(rule: Literal["x.y"]) -> None:\n    pass\n', True, id="annotation"),
    pytest.param('def f():\n    return u"x.y"\n', True, id="unicode-prefix"),
    pytest.param('def f():\n    return r"x.y"\n', True, id="raw-prefix"),
    pytest.param('def f():\n    return """x.y"""\n', True, id="triple-quoted"),
    pytest.param('def f():\n    "x.y"\n', False, id="own-docstring"),
    pytest.param('def f():\n    def g():\n        "x.y"\n    return g\n', False, id="nested-docstring"),
    pytest.param('def f():\n    """Mints "x.y"."""\n', False, id="docstring-prose"),
    pytest.param('def f():\n    class C:\n        "x.y"\n    return C\n', False, id="class-docstring"),
    pytest.param('async def f():\n    "x.y"\n', False, id="async-docstring"),
    pytest.param('def f():\n    return None  # "x.y"\n', False, id="comment"),
    pytest.param("def f():\n    return '\"x.y\"'\n", False, id="quoted-in-string"),
    pytest.param('def f():\n    return "rule \\"x.y\\" fired"\n', False, id="quoted-in-message"),
    pytest.param('def f():\n    return b"x.y"\n', False, id="bytes"),
    pytest.param('def f():\n    return f"x.y"\n', False, id="f-string-without-placeholder"),
    pytest.param('def f():\n    return "x.y" "z"\n', False, id="concatenated-after"),
    pytest.param('def f():\n    return "a" "x.y"\n', False, id="concatenated-before"),
    pytest.param('def f(p):\n    return f"{p}" "x.y"\n', False, id="concatenated-with-f-string"),
    pytest.param("def f(d):\n    return f'{d[\"x.y\"]}'\n", False, id="f-string-braces-double-quoted"),
    pytest.param("def f():\n    return 'x.y'\n", True, id="single-quoted"),
    pytest.param("def f():\n    return '''x.y'''\n", True, id="triple-single-quoted"),
    pytest.param('def f():\n    return "x." "y"\n', True, id="implicit-concatenation"),
    pytest.param('def f():\n    return "x\\x2ey"\n', True, id="escape"),
]


@pytest.mark.parametrize(("source", "holds"), RULE_KEY_CASES)
def test_the_honesty_reading_holds_a_key_only_as_a_code_constant(source: str, holds: bool) -> None:
    """A key counts as a string constant of the code, by value; docstrings, comments and f-strings do not."""
    assert ("x.y" in rule_key_constants(source)) is holds


def _key_as_a_code_constant() -> str:
    return "connector.from-not-provide"


def _key_in_the_docstring_only() -> None:
    """Mints "connector.from-not-provide"."""


def _key_in_a_comment_only() -> None:
    return None  # "connector.from-not-provide"


def _key_inside_a_longer_string() -> str:
    return "see connector.from-not-provide"


def _key_in_an_f_string_only(findings: dict[str, str]) -> str:
    return f"{findings['connector.from-not-provide']}"


def _key_spelled_with_an_escape() -> str:
    return "connector\x2efrom-not-provide"


#: (the callable of this module bound to ``rule:connector.from-not-provide``, whether the honesty check passes it).
HONESTY_CHECK_CASES = [
    pytest.param("_key_as_a_code_constant", True, id="code-constant"),
    pytest.param("_key_in_the_docstring_only", False, id="docstring-only"),
    pytest.param("_key_in_a_comment_only", False, id="comment-only"),
    pytest.param("_key_inside_a_longer_string", False, id="inside-a-longer-string"),
    pytest.param("_key_in_an_f_string_only", False, id="f-string-only"),
    pytest.param("_key_spelled_with_an_escape", True, id="escape-spelling"),
]


@pytest.mark.parametrize(("callable_name", "honest"), HONESTY_CHECK_CASES)
def test_the_honesty_check_reads_the_bound_callable_by_its_code_constants(callable_name: str, honest: bool) -> None:
    """`binding_honesty_failures` itself passes a callable only when its code holds the key as a constant."""
    binding = copy.deepcopy(load_binding())
    binding["rules"]["rule:connector.from-not-provide"] = {"module": __name__, "callable": callable_name}
    failures = binding_honesty_failures(load_contract(), binding)
    named = [failure for failure in failures if failure.startswith("rule:connector.from-not-provide:")]
    assert (not named) is honest, failures


# --- the element-local family, both directions ------------------------------


def _schema_validator_definitions(
    kind_classes: dict[str, type[BaseModel]] | None = None,
) -> dict[tuple[str, str], tuple[str, ...]]:
    """`(defining class name, method name)` -> the fields the decorator names.

    Read from the bound classes' pydantic decorators and keyed on the class that
    DEFINES each one: a validator inherited by five subclasses is one rule, not
    five. Keyed on the definer rather than filtered to the bound class, so a
    validator defined on a base such as `ModelElement` is not invisible.

    *kind_classes* is a parameter so the derivation can be run against a class
    with an inherited validator.
    """
    definitions: dict[tuple[str, str], tuple[str, ...]] = {}
    for model_class in (bound_classes() if kind_classes is None else kind_classes).values():
        decorators = model_class.__pydantic_decorators__
        for name, decorator in decorators.field_validators.items():
            definitions[(decorator.func.__qualname__.split(".")[0], name)] = tuple(decorator.info.fields)
        for name, decorator in decorators.model_validators.items():
            definitions[(decorator.func.__qualname__.split(".")[0], name)] = ()
    return definitions


def _definer_of(model_class: type[BaseModel] | None, method: str) -> str | None:
    """The class that DEFINES *method* on *model_class*, or `None` if it has no such validator.

    Pydantic collects inherited decorators into every subclass's
    `__pydantic_decorators__`, and each one remembers its own `__qualname__`.
    """
    if model_class is None:
        return None
    decorators = model_class.__pydantic_decorators__
    decorator = decorators.field_validators.get(method) or decorators.model_validators.get(method)
    return None if decorator is None else str(decorator.func.__qualname__).split(".")[0]


def element_local_failures(
    contract: dict[str, Any],
    binding: dict[str, Any],
    kind_classes: dict[str, type[BaseModel]] | None = None,
) -> list[str]:
    """Every decorator has an identifier and every identifier has a decorator.

    Element-local identifiers are minted by this contract, so nothing but this
    comparison stops a `@field_validator` added to `schema.py` from being a rule
    the contract has never heard of. `appliesTo` is checked against the
    decorator's own field list, under the serialization alias.

    **A binding names a kind; the comparison is keyed on the class that DEFINES
    the validator** (`_definer_of`), so a base-class validator is declarable.
    What the contract still cannot express is such a rule's SCOPE: `appliesTo`
    is resolved through the one kind the binding names, so a rule that really
    governs every kind is declared as governing one. A base-class validator
    whose scope is every element is a `schema-config` rule bound
    `{module, class, validator}` instead (`class_bound_validators`); a site
    declared both ways is reported.
    """
    failures: list[str] = []
    kind_classes = bound_classes() if kind_classes is None else kind_classes
    declared: dict[tuple[str, str], dict[str, Any]] = {}
    for rule in rules_of(contract, "element-local"):
        bound = binding["rules"].get(rule["id"])
        if bound is None or "method" not in bound:
            failures.append(f"{rule['id']}: an element-local rule needs a validator binding")
            continue
        kind_binding = binding["kinds"].get(bound["kind"])
        if kind_binding is None:
            failures.append(f"{rule['id']}: bound to the undeclared kind {bound['kind']}")
            continue
        site = (
            _definer_of(kind_classes.get(bound["kind"]), bound["method"]) or kind_binding["class"],
            bound["method"],
        )
        if site in declared:
            failures.append(
                f"{rule['id']}: {site[0]}.{site[1]} is already the validator of {declared[site]['id']}; "
                "one decorator is one rule"
            )
            continue
        declared[site] = rule

    definitions = _schema_validator_definitions(kind_classes)
    base_bound = class_bound_validators(binding)
    for site in sorted(set(definitions) - set(declared) - base_bound):
        failures.append(f"{site[0]}.{site[1]}: a validator with no contract identifier")
    for site in sorted(set(declared) & base_bound):
        failures.append(f"{declared[site]['id']}: {site[0]}.{site[1]} is also bound as a schema-config rule")
    for site in sorted(set(declared) - set(definitions)):
        failures.append(f"{declared[site]['id']}: bound to {site[0]}.{site[1]}, which is not a validator there")

    for site in sorted(set(definitions) & set(declared)):
        rule = declared[site]
        bound = binding["rules"][rule["id"]]
        model_class = kind_classes[bound["kind"]]
        aliases = {attribute: (info.alias or attribute) for attribute, info in model_class.model_fields.items()}
        layer, kind = bound["kind"][len("kind:") :].split(".")
        if definitions[site]:
            expected = sorted(f"field:{layer}.{kind}.{aliases[field]}" for field in definitions[site])
        else:
            expected = [bound["kind"]]
        if sorted(rule["appliesTo"]) != expected:
            failures.append(f"{rule['id']}: appliesTo is {sorted(rule['appliesTo'])}, the decorator names {expected}")
    return failures


def test_the_element_local_family_and_schema_pys_decorators_are_the_same_set() -> None:
    assert element_local_failures(load_contract(), load_binding()) == []


def test_the_element_local_count_is_the_decorator_count() -> None:
    """One identifier per decorator, derived from the classes themselves.

    A multi-field decorator is ONE rule with several `appliesTo` entries. A
    `@model_validator` names no field and therefore addresses its own KIND:
    `appliesTo` is a single `kind:` entry. Both shapes are asserted as exact
    sets rather than counts, because a count is satisfied by a
    `@field_validator` whose `appliesTo` was mis-written as its kind.
    """
    contract = load_contract()
    base_validators = class_bound_validators(load_binding())
    assert len(rules_of(contract, "element-local")) == len(set(_schema_validator_definitions()) - base_validators)
    # The number of element-local rules (one per `@field_validator` /
    # `@model_validator` in `schema.py`); moves with every validator added or retired.
    assert len(rules_of(contract, "element-local")) == 146
    multi_field = [rule["id"] for rule in rules_of(contract, "element-local") if len(rule["appliesTo"]) > 1]
    assert sorted(multi_field) == [
        "rule:compositions.composition_member.reference-not-blank",
        "rule:compositions.composition_port.reference-not-blank",
        "rule:compositions.delegation.reference-not-blank",
        "rule:connectors.connector_endpoint.endpoint-not-blank",
        "rule:mapping_sets.map.reference-not-blank",
        "rule:sequences.sequence_step.reference-not-blank",
        "rule:swc.call_returned_event.reference-not-blank",
        "rule:swc.data_event.reference-not-blank",
        "rule:swc.data_read.reference-not-blank",
        "rule:swc.data_write.reference-not-blank",
        "rule:swc.disabled_mode.reference-form",
        "rule:swc.operation_call.reference-not-blank",
        "rule:swc.operation_event.reference-not-blank",
        "rule:tasks.task_runnable_ref.reference-not-blank",
    ]
    kind_addressed = {
        rule["id"]: rule["appliesTo"][0]
        for rule in rules_of(contract, "element-local")
        if rule["appliesTo"][0].startswith("kind:")
    }
    assert kind_addressed == {
        "rule:compositions.composition_member.type-form": "kind:compositions.composition_member",
        "rule:connectors.connector_endpoint.type-form": "kind:connectors.connector_endpoint",
        # Exactly one of `swc` and `instance`: a statement about the entry.
        "rule:tasks.task_runnable_ref.selector-exactly-one": "kind:tasks.task_runnable_ref",
        "rule:sequences.sequence_step.selector-exactly-one": "kind:sequences.sequence_step",
        "rule:implementation_types.pointer.target-not-blank": "kind:implementation_types.pointer",
        "rule:application_types.range.bounds-coherent": "kind:application_types.range",
        "rule:implementation_types.reference_type.base-not-blank": "kind:implementation_types.reference_type",
        "rule:implementation_types.value_type.base-and-range-coherent": "kind:implementation_types.value_type",
        "rule:interfaces.data_element.calibration-access-supported": "kind:interfaces.data_element",
        # The side of a prototype's type: exactly one of two fields.
        "rule:interfaces.data_element.type-form": "kind:interfaces.data_element",
        "rule:interfaces.argument.type-form": "kind:interfaces.argument",
        "rule:swc.variable.type-form": "kind:swc.variable",
        # A property stated in at most one of its two forms, and an
        # enumeration's values in exactly one.
        "rule:application_types.application_type.unit-form": "kind:application_types.application_type",
        "rule:application_types.application_type.conversion-form": "kind:application_types.application_type",
        "rule:application_types.application_type.range-form": "kind:application_types.application_type",
        "rule:application_types.enum.literals-form": "kind:application_types.enum",
        "rule:data_constraints.data_constr.bounds-coherent": "kind:data_constraints.data_constr",
        # An interface stub's lists matched to its `external_dest`.
        "rule:interfaces.external_interface.member-kind": "kind:interfaces.external_interface",
        # A scale's two limits judged together.
        "rule:application_types.conversion.limits-coherent": "kind:application_types.conversion",
        "rule:compu_methods.linear.limits-coherent": "kind:compu_methods.linear",
        # The retired `wcet_us` key, read off the raw mapping before any field
        # validator; and a runnable's budget and its type declared together.
        "rule:swc.runnable.wcet.retired-spelling": "kind:swc.runnable",
        "rule:tasks.task.wcet.retired-spelling": "kind:tasks.task",
        "rule:swc.runnable.wcet_type.paired": "kind:swc.runnable",
        # Two retired keys, read off the raw mapping as `wcet.retired-spelling` is.
        "rule:requirements.requirement.retired-links": "kind:requirements.requirement",
        "rule:requirements.requirement.retired-status": "kind:requirements.requirement",
        # Read off the source and the stub flag beside the field: a statement about the requirement.
        "rule:requirements.requirement.import_source.imported-only": "kind:requirements.requirement",
        # A call's companions only with its synchrony, judged over the whole entry.
        "rule:swc.operation_call.asynchronous-fields": "kind:swc.operation_call",
    }


def test_an_undeclared_validator_fails_the_element_local_gate() -> None:
    """A validator with no contract identifier fails (simulated by removing its rule from the contract)."""
    contract = shipped_contract()
    removed = next(rule for rule in contract["rules"] if rule["id"] == "rule:tasks.task.partition.not-blank")
    contract["rules"].remove(removed)
    failures = element_local_failures(contract, load_binding())
    assert any("Task.partition_must_not_be_blank" in failure for failure in failures)


def test_a_misdirected_element_local_applies_to_is_caught() -> None:
    contract = shipped_contract()
    rule = next(rule for rule in contract["rules"] if rule["id"] == "rule:tasks.task.partition.not-blank")
    rule["appliesTo"] = ["field:tasks.task.priority"]
    failures = element_local_failures(contract, load_binding())
    assert any("rule:tasks.task.partition.not-blank" in failure for failure in failures)


def _bind_an_element_local_rule_to_a_callable(binding: dict[str, Any]) -> None:
    binding["rules"]["rule:tasks.task.partition.not-blank"] = {
        "module": "swcraft_tools.validator.scheduling",
        "callable": "check_task_consistency",
    }


def _bind_an_element_local_rule_to_an_undeclared_kind(binding: dict[str, Any]) -> None:
    binding["rules"]["rule:tasks.task.partition.not-blank"]["kind"] = "kind:tasks.gadget"


def _bind_an_element_local_rule_to_a_plain_method(binding: dict[str, Any]) -> None:
    binding["rules"]["rule:tasks.task.partition.not-blank"]["method"] = "model_dump"


ELEMENT_LOCAL_PERTURBATIONS: tuple[tuple[str, Callable[[dict[str, Any]], None], str], ...] = (
    (
        "an element-local rule bound to a callable",
        _bind_an_element_local_rule_to_a_callable,
        "an element-local rule needs a validator binding",
    ),
    (
        "an element-local rule bound to an undeclared kind",
        _bind_an_element_local_rule_to_an_undeclared_kind,
        "bound to the undeclared kind kind:tasks.gadget",
    ),
    (
        "an element-local rule bound to a method that is not a validator",
        _bind_an_element_local_rule_to_a_plain_method,
        "which is not a validator there",
    ),
)


@pytest.mark.parametrize(
    ("case", "perturb", "expected"),
    ELEMENT_LOCAL_PERTURBATIONS,
    ids=[case for case, _, _ in ELEMENT_LOCAL_PERTURBATIONS],
)
def test_a_misbound_element_local_rule_is_caught(
    case: str,
    perturb: Callable[[dict[str, Any]], None],
    expected: str,
) -> None:
    """Each binding-side branch bites, including a bound method that is no longer a validator."""
    binding = copy.deepcopy(load_binding())
    perturb(binding)
    failures = element_local_failures(load_contract(), binding)
    assert any(expected in failure for failure in failures), (case, failures)


class _ElementWithACrossCuttingRule(schema.ModelElement):
    """A validator defined on `ModelElement`, the likely home of the next cross-cutting rule."""

    @model_validator(mode="after")
    def every_element_is_addressable(self) -> _ElementWithACrossCuttingRule:
        return self


class _TaskInheritingACrossCuttingRule(_ElementWithACrossCuttingRule, schema.Task):
    """The bound class. Its extra validator is defined one level up, not here."""


def test_a_validator_defined_on_a_base_class_is_not_invisible_to_the_gate() -> None:
    """A validator inherited from a base class is demanded a contract identifier."""
    kind_classes = dict(bound_classes())
    kind_classes["kind:tasks.task"] = _TaskInheritingACrossCuttingRule
    failures = element_local_failures(load_contract(), load_binding(), kind_classes)
    assert any("_ElementWithACrossCuttingRule.every_element_is_addressable" in failure for failure in failures), (
        failures
    )
    assert any("a validator with no contract identifier" in failure for failure in failures), failures


def test_a_validator_defined_on_a_base_class_can_be_declared_and_bound() -> None:
    """A base-class validator can be declared and bound through one inheriting kind.

    Guards a gate no binding could satisfy. The rule's SCOPE is still not
    expressible (see `element_local_failures`).
    """
    kind_classes = dict(bound_classes())
    kind_classes["kind:tasks.task"] = _TaskInheritingACrossCuttingRule

    contract = copy.deepcopy(load_contract())
    contract["rules"].append(
        {
            "id": "rule:tasks.task.addressable",
            "family": "element-local",
            "summary": "Every element is addressable.",
            "appliesTo": ["kind:tasks.task"],
        }
    )
    binding = copy.deepcopy(load_binding())
    binding["rules"]["rule:tasks.task.addressable"] = {
        "kind": "kind:tasks.task",
        "method": "every_element_is_addressable",
    }

    assert element_local_failures(contract, binding, kind_classes) == []


def test_two_rules_bound_to_one_validator_are_caught() -> None:
    """Two identifiers bound to one decorator are reported, not collapsed by the definer key."""
    contract = copy.deepcopy(load_contract())
    original = next(rule for rule in contract["rules"] if rule["id"] == "rule:tasks.task.period.positive")
    contract["rules"].append({**copy.deepcopy(original), "id": "rule:tasks.task.period.positive-again"})
    binding = copy.deepcopy(load_binding())
    binding["rules"]["rule:tasks.task.period.positive-again"] = copy.deepcopy(
        binding["rules"]["rule:tasks.task.period.positive"]
    )

    failures = element_local_failures(contract, binding)
    assert any("is already the validator of" in failure for failure in failures), failures


def test_the_base_class_bool_validator_is_bound_by_its_class_and_nowhere_else() -> None:
    """`{module, class, validator}` binds exactly the base-class validator; without it the validator is refused."""
    binding = load_binding()
    assert binding["rules"]["rule:model.number-not-bool"] == {
        "module": "swcraft_tools.schema",
        "class": "ModelElement",
        "validator": "a_bool_is_not_a_number",
    }
    assert class_bound_validators(binding) == {("ModelElement", "a_bool_is_not_a_number")}
    assert element_local_failures(load_contract(), binding) == []

    unbound = copy.deepcopy(binding)
    del unbound["rules"]["rule:model.number-not-bool"]
    failures = element_local_failures(load_contract(), unbound)
    assert failures == ["ModelElement.a_bool_is_not_a_number: a validator with no contract identifier"]


def test_a_base_class_validator_bound_both_ways_is_caught() -> None:
    """The same validator declared element-local beside its `schema-config` binding is two rules for one decorator."""
    contract = copy.deepcopy(load_contract())
    contract["rules"].append(
        {
            "id": "rule:tasks.task.number-not-bool",
            "family": "element-local",
            "summary": "No bool in a number field.",
            "appliesTo": ["kind:tasks.task"],
        }
    )
    binding = copy.deepcopy(load_binding())
    binding["rules"]["rule:tasks.task.number-not-bool"] = {
        "kind": "kind:tasks.task",
        "method": "a_bool_is_not_a_number",
    }
    failures = element_local_failures(contract, binding)
    assert any("is also bound as a schema-config rule" in failure for failure in failures), failures


# --- the schema-config family: a DERIVED appliesTo ---------------------------


def model_element_config_keys() -> dict[str, Any]:
    """`ModelElement.model_config`, as a plain dict the gate can be handed."""
    return dict(schema.ModelElement.model_config)


def schema_config_failures(
    contract: dict[str, Any],
    binding: dict[str, Any],
    kind_classes: dict[str, type[BaseModel]],
) -> list[str]:
    """The governed field set is computed, then compared with the declaration, in both directions.

    The derivation is scoped to the classes that inherit the configured class,
    for a `model_config` key and a base-class validator alike.
    """
    failures: list[str] = []
    for rule in rules_of(contract, "schema-config"):
        bound = binding["rules"].get(rule["id"])
        if bound is None or ("configKey" not in bound and "validator" not in bound):
            failures.append(f"{rule['id']}: a schema-config rule needs a config or validator binding")
            continue
        governing = bound.get("configKey") or bound["validator"]
        predicate = (CONFIG_GOVERNED_FIELDS if "configKey" in bound else VALIDATOR_GOVERNED_FIELDS).get(governing)
        if predicate is None:
            failures.append(
                f"{rule['id']}: no derivation is known for {governing!r}, so its appliesTo cannot be checked"
            )
            continue
        configured = getattr(importlib.import_module(bound["module"]), bound["class"])
        kind_names = contract_kind_names(contract, kind_classes)
        governed: set[str] = set()
        for layer in contract["layers"]:
            for kind in layer["kinds"]:
                model_class = kind_classes.get(kind["id"])
                if model_class is None or not issubclass(model_class, configured):
                    continue
                layer_name = layer["name"]
                for name, projection in structural_projection(model_class, kind_names).items():
                    if predicate(projection):
                        governed.add(f"field:{layer_name}.{kind['kind']}.{name}")
        declared = set(rule["appliesTo"])
        for entry in sorted(governed - declared):
            failures.append(f"{rule['id']}: {entry} is governed by {governing} and is not declared")
        for entry in sorted(declared - governed):
            failures.append(f"{rule['id']}: {entry} is declared and is not governed by {governing}")
    return failures


def test_the_schema_config_applies_to_is_the_derived_field_set() -> None:
    assert schema_config_failures(load_contract(), load_binding(), bound_classes()) == []


def test_the_governed_set_is_every_float_field_of_every_element() -> None:
    """The float fields, named, so the derivation has a visible result.

    The config sits on the base class because a per-field `v < 0` guard passes
    NaN (`NaN < 0` is `False`).
    """
    rule = next(rule for rule in rules_of(load_contract(), "schema-config") if rule["id"] == "rule:model.float-finite")
    assert sorted(rule["appliesTo"]) == [
        "field:application_types.conversion.factor",
        "field:application_types.conversion.offset",
        "field:application_types.conversion_limit_bound.value",
        "field:application_types.range.max",
        "field:application_types.range.min",
        "field:compu_methods.linear.factor",
        "field:compu_methods.linear.offset",
        "field:compu_methods.linear_limit_bound.value",
        "field:data_constraints.data_constr.max",
        "field:data_constraints.data_constr.min",
        "field:hardware.core.threshold",
        "field:hardware.memory.threshold",
        "field:implementation_types.value_type.value_max",
        "field:implementation_types.value_type.value_min",
        "field:swc.operation_call.timeout",
        "field:swc.port_com_spec.alive_timeout",
        "field:swc.runnable.min_start_interval",
        "field:swc.timing_event.period",
        "field:tasks.task.period",
    ]


class _TaskWithAnotherFloat(schema.Task):
    """A float field added to a bound class without touching the contract."""

    ratio: float = 0.5


def test_a_new_float_field_fails_until_it_is_declared() -> None:
    contract = load_contract()
    kind_classes = dict(bound_classes())
    kind_classes["kind:tasks.task"] = _TaskWithAnotherFloat
    failures = schema_config_failures(contract, load_binding(), kind_classes)
    assert any("field:tasks.task.ratio" in failure and "is not declared" in failure for failure in failures)


def test_a_declared_field_that_is_not_governed_fails() -> None:
    contract = shipped_contract()
    rule = next(rule for rule in rules_of(contract, "schema-config"))
    rule["appliesTo"] = sorted([*rule["appliesTo"], "field:tasks.task.priority"])
    failures = schema_config_failures(contract, load_binding(), bound_classes())
    assert any("field:tasks.task.priority" in failure and "is not governed" in failure for failure in failures)


def test_a_schema_config_rule_with_no_config_binding_is_caught() -> None:
    """A `schema-config` rule bound in any other form than `configKey` is reported."""
    binding = copy.deepcopy(load_binding())
    del binding["rules"]["rule:model.float-finite"]["configKey"]
    failures = schema_config_failures(load_contract(), binding, bound_classes())
    assert any("needs a config or validator binding" in failure for failure in failures), failures


class _TaskWithAnotherInteger(schema.Task):
    """An integer field added to a bound class without touching the contract."""

    retries: int = 0


def test_a_new_number_field_fails_the_bool_rule_until_it_is_declared() -> None:
    kind_classes = dict(bound_classes())
    kind_classes["kind:tasks.task"] = _TaskWithAnotherInteger
    failures = schema_config_failures(load_contract(), load_binding(), kind_classes)
    assert any(
        failure.startswith("rule:model.number-not-bool: field:tasks.task.retries") and "is not declared" in failure
        for failure in failures
    ), failures


def test_a_validator_with_no_known_derivation_is_refused_rather_than_trusted() -> None:
    binding = copy.deepcopy(load_binding())
    binding["rules"]["rule:model.number-not-bool"]["validator"] = "some_other_validator"
    failures = schema_config_failures(load_contract(), binding, bound_classes())
    assert any("no derivation is known for 'some_other_validator'" in failure for failure in failures), failures


def test_a_float_inside_a_collection_is_governed_too() -> None:
    """`allow_inf_nan` reaches a `list[float]`, and so must the derivation."""

    class _TaskWithAFloatCollection(schema.Task):
        ratios: list[float] = []

    contract = load_contract()
    kind_classes = dict(bound_classes())
    kind_classes["kind:tasks.task"] = _TaskWithAFloatCollection
    failures = schema_config_failures(contract, load_binding(), kind_classes)
    assert any("field:tasks.task.ratios" in failure and "is not declared" in failure for failure in failures), failures


def test_a_config_key_with_no_known_derivation_is_refused_rather_than_trusted() -> None:
    """An unknown `configKey` fails rather than falling back to the hand-written declared list."""
    contract = shipped_contract()
    binding = copy.deepcopy(load_binding())
    binding["rules"]["rule:model.float-finite"]["configKey"] = "str_max_length"
    failures = schema_config_failures(contract, binding, bound_classes())
    assert any("no derivation is known" in failure for failure in failures)


# --- the reverse direction: `model_config` itself ---------------------------


def model_config_failures(
    config: dict[str, Any],
    contract: dict[str, Any],
    binding: dict[str, Any],
    exempt: dict[str, str] | None = None,
) -> list[str]:
    """Every `model_config` key is either a declared rule or a named exemption.

    *config* and *exempt* are parameters so the gate can be run against a key
    or an exemption added next.
    """
    exemptions = MODEL_CONFIG_WITHOUT_VALIDATION_MEANING if exempt is None else exempt
    declared = {
        binding["rules"][rule["id"]]["configKey"]
        for rule in rules_of(contract, "schema-config")
        if "configKey" in binding["rules"].get(rule["id"], {})
    }
    failures: list[str] = []
    for key in sorted(config):
        if key in declared or key in exemptions:
            continue
        failures.append(
            f"model_config key {key!r} is neither a declared schema-config rule nor a named no-validation-meaning key"
        )
    for key in sorted(declared & set(exemptions)):
        failures.append(f"model_config key {key!r} is both a declared rule and exempt")
    for key, reason in exemptions.items():
        if not reason.strip():
            failures.append(f"model_config key {key!r} is exempt with no reason")
    return failures


def test_every_model_config_key_is_declared_or_named_exempt() -> None:
    assert model_config_failures(model_element_config_keys(), load_contract(), load_binding()) == []


def test_a_key_that_is_both_declared_and_exempt_is_caught() -> None:
    """An exemption for a key that is already a rule is a contradiction, not a note."""
    failures = model_config_failures(
        model_element_config_keys(),
        load_contract(),
        load_binding(),
        exempt={"allow_inf_nan": "listed as carrying no validation meaning"},
    )
    assert any("is both a declared rule and exempt" in failure for failure in failures), failures


def test_an_exemption_with_no_reason_is_caught() -> None:
    """An exemption is a claim, and the map is where it has to be argued."""
    failures = model_config_failures(
        {**model_element_config_keys(), "str_max_length": 128},
        load_contract(),
        load_binding(),
        exempt={"str_max_length": "   "},
    )
    assert any("is exempt with no reason" in failure for failure in failures), failures


def test_the_next_model_config_key_cannot_take_effect_unannounced() -> None:
    """`str_max_length` on the base class would constrain every string field; adding it fails."""
    failures = model_config_failures(
        {**model_element_config_keys(), "str_max_length": 128},
        load_contract(),
        load_binding(),
    )
    assert any("str_max_length" in failure for failure in failures)


# --- `appliesTo` resolves, for every family ---------------------------------


def applies_to_failures(contract: dict[str, Any]) -> list[str]:
    """Every `appliesTo` entry names a layer, kind or field the contract declares."""
    entries = _entry_identifiers(contract)
    failures: list[str] = []
    for rule in contract["rules"]:
        if not rule["appliesTo"]:
            failures.append(f"{rule['id']}: appliesTo is empty")
        for entry in rule["appliesTo"]:
            if entry not in entries:
                failures.append(f"{rule['id']}: appliesTo names {entry}, which the contract does not declare")
    return failures


def test_every_rule_applies_to_something_the_contract_declares() -> None:
    assert applies_to_failures(load_contract()) == []


def test_an_applies_to_naming_an_undeclared_entry_is_caught() -> None:
    contract = shipped_contract()
    contract["rules"][0]["appliesTo"] = ["field:swc.swc.owner"]
    assert any("which the contract does not declare" in failure for failure in applies_to_failures(contract))


def test_a_rule_that_applies_to_nothing_is_caught() -> None:
    """An empty `appliesTo` fails this gate itself, not only the meta-schema's `minItems: 1`."""
    contract = shipped_contract()
    contract["rules"][0]["appliesTo"] = []
    assert any("appliesTo is empty" in failure for failure in applies_to_failures(contract))


# --- the cross-element family: `appliesTo` against the emission sites --------
#
# The cross-element `appliesTo` lists are hand-authored, and
# `applies_to_failures` only asks whether each entry *resolves*, never whether
# it is the right entry.
#
# The independent signal is the finding's own **subjects**: a `ConsistencyIssue`
# (and a `resource_analysis.Finding`) carries the model places it is about, and a
# `Subject`'s first member is a layer name. Those are read out of the emitting
# module's source below and compared with the layers `appliesTo` names.


def test_every_cross_element_rule_applies_to_the_layers_it_reports_at() -> None:
    assert cross_element_layer_failures(load_contract()) == []


def test_the_reviewers_misdirected_applies_to_is_caught() -> None:
    """A cross-element rule pointed at a layer it never reports at fails, although the entry resolves."""
    contract = shipped_contract()
    rule = next(rule for rule in contract["rules"] if rule["id"] == "rule:connector.from-not-provide")
    rule["appliesTo"] = ["field:tasks.task.priority"]
    failures = cross_element_layer_failures(contract)
    # `in`, not `==`: an unrelated failure elsewhere must not fail this test.
    assert "rule:connector.from-not-provide: reported at layer connectors, which its appliesTo does not name" in (
        failures
    )


def test_the_derivation_reads_every_cross_element_rule() -> None:
    """No residue: every cross-element rule is observed, none by an unread site, and every site attributed.

    `emission_layers` writes `None` for both ways of observing nothing, so **zero** sites are unreadable and
    **zero** resolve to an empty set of layers; a site attributed to no declared rule is a key no rule id matches.
    If a refactor of the validator puts a subject expression or a rule identifier beyond `EmissionScan`, teach the
    scan the new shape rather than shrink the denominator or relax the assertion.
    """
    contract = load_contract()
    observed = emission_layers(contract)
    # The number of cross-element rules the contract declares; moves with every
    # rule minted or retired.
    assert len(rules_of(contract, "cross-element")) == 209
    assert sorted(observed) == sorted(rule["id"] for rule in rules_of(contract, "cross-element"))
    unread = sorted(rule for rule, sites in observed.items() if any(site is None for site in sites))
    assert unread == []


def test_no_emitting_module_binds_one_name_to_two_defs_in_one_scope() -> None:
    """No module or function scope of an emitting module binds one name with two `def`s, and every scope pairs.

    Which of two `def`s of one scope a call reaches is a runtime choice the scan cannot settle; a scope the
    scan could not pair with its symbol table resolves no call. A class body is exempt (an `@overload` group,
    a property's setter).
    """
    failures: list[str] = []
    for module_name in emission_modules(load_binding(), load_contract()):
        module = importlib.import_module(module_name)
        scopes = Scopes(ast.parse(source := inspect.getsource(module)), source)
        failures += [f"{module_name}: {collision}" for collision in scopes.collisions()]
        failures += [f"{module_name}: unpaired scope at line {line}" for line in scopes.unpaired()]
    assert failures == []


CROSS_ELEMENT_LAYER_PERTURBATIONS: tuple[tuple[str, Callable[[dict[str, Any]], None], str], ...] = (
    (
        "a rule nothing emits",
        lambda observed: observed.pop("rule:connector.from-not-provide"),
        "no emission site names it",
    ),
    (
        "a rule emitted at a site the scan cannot read",
        lambda observed: observed.__setitem__("rule:connector.from-not-provide", [None]),
        "an emission site yields no layer",
    ),
    (
        "a rule emitted at a site the scan reads as empty",
        lambda observed: observed.__setitem__("rule:connector.from-not-provide", [frozenset()]),
        "an emission site yields no layer",
    ),
    (
        "a rule reported at a layer it does not name",
        lambda observed: observed.__setitem__("rule:connector.from-not-provide", [frozenset({"tasks"})]),
        "reported at layer tasks, which its appliesTo does not name",
    ),
)


@pytest.mark.parametrize(
    ("case", "perturb", "expected"),
    CROSS_ELEMENT_LAYER_PERTURBATIONS,
    ids=[case for case, _, _ in CROSS_ELEMENT_LAYER_PERTURBATIONS],
)
def test_each_cross_element_layer_branch_bites(
    case: str,
    perturb: Callable[[dict[str, Any]], None],
    expected: str,
) -> None:
    observed = dict(emission_layers())
    perturb(observed)
    failures = cross_element_layer_failures(load_contract(), observed)
    assert any(expected in failure for failure in failures), (case, failures)


# ---------------------------------------------------------------------------
# The runnable's three access lists, as the contract declares them
# ---------------------------------------------------------------------------
#
# The bidirectional gate proves `schema.py` and the contract describe the same
# shapes, not that they are the intended ones: a composite collection keyed by
# the pair, omitted at its empty default, whose member kind belongs to the
# runnable alone. Each expectation is written out by hand: the expected value
# may not be read from the document it checks.

#: `(member kind, composite identity)` per access list. `by` is deliberately
#: absent from `reads`' identity: it is the receive form, and one pair may not
#: appear once in each form (`rule:swc.runnable.reads.no-duplicate-entry`).
ACCESS_LISTS: dict[str, tuple[str, list[str]]] = {
    "reads": ("data_read", ["port", "element"]),
    "writes": ("data_write", ["port", "element"]),
    "calls": ("operation_call", ["port", "operation"]),
}

#: Per member kind: the list it fills, its bound class and its fields in
#: declaration order.
ACCESS_KINDS: dict[str, tuple[str, str, list[str]]] = {
    "kind:swc.data_read": ("reads", "DataReadRef", ["port", "element", "by", "name", "uuid"]),
    "kind:swc.data_write": ("writes", "DataWriteRef", ["port", "element", "by", "name", "uuid"]),
    "kind:swc.operation_call": (
        "calls",
        "OperationCallRef",
        ["port", "operation", "asynchronous", "poll", "result", "timeout", "name", "uuid"],
    ),
}

#: The six element-local rules, each bound to the validator that mints it: the
#: three duplicate guards on the runnable and the three blank guards on the
#: entry classes (the `task_runnable_ref` / `sequence_step` precedent).
ACCESS_RULES: dict[str, tuple[str, str, list[str]]] = {
    "rule:swc.runnable.reads.no-duplicate-entry": ("kind:swc.runnable", "reads_must_not_have_duplicates", ["reads"]),
    "rule:swc.runnable.writes.no-duplicate-entry": (
        "kind:swc.runnable",
        "writes_must_not_have_duplicates",
        ["writes"],
    ),
    "rule:swc.runnable.calls.no-duplicate-entry": ("kind:swc.runnable", "calls_must_not_have_duplicates", ["calls"]),
    "rule:swc.data_read.reference-not-blank": (
        "kind:swc.data_read",
        "ref_fields_must_not_be_empty",
        ["port", "element"],
    ),
    "rule:swc.data_write.reference-not-blank": (
        "kind:swc.data_write",
        "ref_fields_must_not_be_empty",
        ["port", "element"],
    ),
    "rule:swc.operation_call.reference-not-blank": (
        "kind:swc.operation_call",
        "ref_fields_must_not_be_empty",
        ["port", "operation"],
    ),
}


def _shipped_kind_decls() -> dict[str, dict[str, Any]]:
    return {kind["id"]: kind for layer in load_contract()["layers"] for kind in layer["kinds"]}


def test_the_three_access_lists_are_composite_collections_omitted_at_default() -> None:
    """Each access list is `list[<kind>]`, default `[]`, composite identity, omitted at default.

    Without `omitAtDefault` the generic writer, which emits an empty list at
    default, would add `reads: []` and its siblings to every rewritten SWC file.
    The class's own default is checked beside it.
    """
    fields = contract_field_decls(load_contract())
    runnable = bound_classes()["kind:swc.runnable"]
    for name, (member_kind, identity) in ACCESS_LISTS.items():
        declared = fields[("runnable", name)]
        assert declared["id"] == f"field:swc.runnable.{name}"
        assert declared["type"] == f"list[{member_kind}]"
        assert declared["required"] is False and declared["immutable"] is False
        assert declared["default"] == []
        assert declared["omitAtDefault"] is True, f"{name}: D3a — the empty list must be left out of the file"
        assert declared["collection"] == {
            "kind": "list",
            "memberIdentity": "composite",
            "memberKinds": [member_kind],
            "identityFields": identity,
        }
        assert "reference" not in declared and "relation" not in declared, (
            f"{name}: an access names a port of its OWN component, never another layer's element"
        )
        info = runnable.model_fields[name]
        assert not info.is_required() and info.default == []


def test_the_three_access_kinds_are_member_only_of_the_runnable_and_bound_to_their_classes() -> None:
    """Each member kind belongs to exactly one list of the runnable, and `by` has its declared form per kind.

    A call refuses `by` by shape: the field is absent from its kind and its class.
    """
    kinds = _shipped_kind_decls()
    binding = load_binding()["kinds"]
    classes = bound_classes()
    for kind_id, (list_name, class_name, names) in ACCESS_KINDS.items():
        kind = kinds[kind_id]
        assert kind["memberOnly"] is True
        assert kind["memberOf"] == [{"kind": "runnable", "field": list_name}]
        assert [field["name"] for field in kind["fields"]] == names
        assert binding[kind_id]["class"] == class_name
        assert classes[kind_id].__name__ == class_name
        assert list(classes[kind_id].model_fields) == names
        for field in kind["fields"]:
            # `by` is a form, `name` a stated SHORT-NAME, a call's synchrony and companions are
            # options, and `uuid` the AUTOSAR UUID: none is part of the pair that identifies the entry.
            if field["name"] not in ("by", "name", "asynchronous", "poll", "result", "timeout", "uuid"):
                assert field["required"] is True and field["immutable"] is True, field["id"]
        name = next(field for field in kind["fields"] if field["name"] == "name")
        assert name["required"] is False and name["default"] is None and name["immutable"] is False
    by = next(field for field in kinds["kind:swc.data_read"]["fields"] if field["name"] == "by")
    assert by["required"] is False and by["default"] is None and by["immutable"] is False
    assert by["enum"] == ["value", "implicit"]
    write_by = next(field for field in kinds["kind:swc.data_write"]["fields"] if field["name"] == "by")
    assert write_by["required"] is False and write_by["default"] is None and write_by["enum"] == ["implicit"]
    assert "by" not in classes["kind:swc.operation_call"].model_fields


def test_the_runnable_description_names_its_three_access_lists() -> None:
    """The runnable's description, shown as the editor's hover and on the guide's model page, names its access lists."""
    description = _shipped_kind_decls()["kind:swc.runnable"]["description"]
    for name in ("`reads`", "`writes`", "`calls`"):
        assert name in description, f"the runnable's description does not name {name}"
    assert (
        "mapped to an OS task through the task's `runnables` list, by its component — "
        "the type by `swc` or the occurrence by `instance`" in description
    )


def test_the_six_element_local_access_rules_are_bound_to_their_validators() -> None:
    """Each of the six rules resolves to the decorator that mints it, and names exactly its fields.

    The set gate cannot see a rule re-bound to a neighbour's guard of the same shape.
    """
    contract = load_contract()
    binding = load_binding()["rules"]
    classes = bound_classes()
    declared = {rule["id"]: rule for rule in rules_of(contract, "element-local")}
    for rule_id, (kind_id, method, fields) in ACCESS_RULES.items():
        assert binding[rule_id] == {"kind": kind_id, "method": method}, rule_id
        validators = classes[kind_id].__pydantic_decorators__.field_validators
        assert method in validators, f"{kind_id} has no validator {method}"
        assert list(validators[method].info.fields) == fields, rule_id
        kind_prefix = kind_id.removeprefix("kind:")
        assert declared[rule_id]["appliesTo"] == [f"field:{kind_prefix}.{field}" for field in fields], rule_id
