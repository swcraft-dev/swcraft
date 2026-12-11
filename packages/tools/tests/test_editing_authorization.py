"""The two authorization gates and the safety guard's trigger.

1. **Gate 1 and gate 2**, over the operations the request states and the delta
   the staged result produced: *every* uncovered entry is reported, and there is
   no partial approval.
2. **The gates' deliberate asymmetry.** An out-of-scope no-op ``update`` is
   refused by gate 1 while gate 2 would admit it; the in-scope and unscoped
   no-op cases are closed upstream by the ``touched`` rule.
3. **The one import boundary**, read off the import graph of
   ``editing/safety_guard.py``: the four classifiers, their types and their error
   are imported from ``authorization.py``, never forked, and nothing else is.
4. **Safety-guard parity.** The address predicate fires on exactly the changes
   ``classify_safety_act`` fires on, in both directions, and the delta route's
   verdict equals the call route's.

The parity elements are read out of a real snapshot, because the classifier
compares against model objects and a hand-made literal would let this file
agree with itself while disagreeing with the reader.
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from editing_authorization_support import (
    SWC,
    baseline_component,
    baseline_requirement,
    baseline_snapshot,
    delta_entry,
    hardware,  # noqa: F401 - the fixture, found by name
    project,  # noqa: F401 - the fixture, found by name
    terse_address,
)
from swcraft_tools import authorization as legacy_authorization
from swcraft_tools.differ import diff_snapshots
from swcraft_tools.editing import safety_guard
from swcraft_tools.editing.address import Address, ScopeEntry
from swcraft_tools.editing.authorization import (
    HARDWARE_LAYER,
    SAFETY_FIELDS,
    SAFETY_MEMBER_FIELDS,
    UNAUTHORIZED_DELTA,
    ApprovalDecision,
    ApprovalMismatchError,
    gate_delta,
    gate_requested_operations,
    parse_approved_scope,
)
from swcraft_tools.editing.delta import project_delta
from swcraft_tools.editing.protocol import (
    CreateOperation,
    DeltaEntry,
    RemoveOperation,
    UpdateOperation,
)
from swcraft_tools.editing.safety_guard import is_safety_relevant, safety_verdict
from swcraft_tools.schema import (
    Composition,
    Core,
    DataTypeMap,
    Hardware,
    MappingSet,
    Memory,
    Processor,
    Requirement,
    SWComponent,
)
from swcraft_tools.snapshot import ModelSnapshot, load_snapshot

# Helpers

GUARD_MODULE = Path(__file__).resolve().parents[1] / "src" / "swcraft_tools" / "editing" / "safety_guard.py"


def _scope(*entries: tuple[str, Address]) -> tuple[ScopeEntry, ...]:
    return tuple(ScopeEntry(operation=operation, address=address) for operation, address in entries)


#: `rule:safety.component-below-requirements`, spelled once for the class that
#: measures it going quiet.
RULE_BELOW_REQUIREMENTS = "safety.component-below-requirements"


SWC_DESCRIPTION = terse_address("swc", "ExampleSWC", "description")
CONNECTOR = terse_address("connectors", "Example_to_Consumer")

#: The address one admitted core has: the field, then the member's own value
#: (``accessible`` is a ``whole_value`` collection). Asserted against the
#: projection by
#: :meth:`TestTheAdmissionsDeltaShape.test_admitting_a_core_is_a_create_at_the_members_own_address`.
ACCESSIBLE_MEMBER = terse_address(HARDWARE_LAYER, "RAM0", "accessible", {"member": "CORE1"})


def _ram0_delta(
    project_root: Path,
    edit: Callable[[dict[str, Any]], None],
    *,
    prepare: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[list[DeltaEntry], ModelSnapshot]:
    """The delta *edit* produces over ``RAM0``, and the baseline snapshot it is classified against.

    *prepare* runs before the baseline is taken, so a narrowing or a reordering
    has something to narrow.
    """
    model_root = project_root / "model"
    document_path = model_root / "hardware" / "RAM0.yaml"

    def _write(document: dict[str, Any]) -> None:
        document_path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")

    def _read() -> dict[str, Any]:
        return yaml.safe_load(document_path.read_text(encoding="utf-8"))

    if prepare is not None:
        document = _read()
        prepare(document)
        _write(document)
    baseline = load_snapshot(str(model_root))
    document = _read()
    edit(document)
    _write(document)
    staged = load_snapshot(str(model_root))
    delta = project_delta(diff_snapshots(baseline, staged), baseline=baseline, staged=staged)
    return delta, baseline


def _accessible(*cores: str) -> Callable[[dict[str, Any]], None]:
    """An edit that sets ``RAM0.accessible`` to exactly *cores*, in that order."""

    def edit(document: dict[str, Any]) -> None:
        document["accessible"] = list(cores)

    return edit


# The scope itself


class TestApprovedScope:
    """``None`` and ``[]`` are two different statements, and stay two."""

    def test_absent_is_unscoped(self) -> None:
        assert parse_approved_scope(None) is None

    def test_empty_is_nothing_approved(self) -> None:
        # Not `None`: an empty list states that nothing is approved.
        assert parse_approved_scope([]) == ()

    def test_entries_are_parsed_into_the_address_model(self) -> None:
        parsed = parse_approved_scope([{"operation": "update", "address": {"layer": "swc", "element": "ExampleSWC"}}])
        assert parsed == _scope(("update", SWC))


# Gate 1 — step 0, over the operations the request states


class TestGateOne:
    """Over the ``{operation, address}`` list the request states, reading nothing."""

    REMOVE_CONNECTOR = RemoveOperation(address=CONNECTOR)
    REMOVE_SWC = RemoveOperation(address=SWC)

    def test_an_unscoped_run_is_not_gated(self) -> None:
        # Without a scope the user's standing authority over their own files applies.
        assert gate_requested_operations([self.REMOVE_SWC], None) is None

    def test_an_empty_scope_covers_nothing(self) -> None:
        violation = gate_requested_operations([self.REMOVE_CONNECTOR, self.REMOVE_SWC], ())
        assert violation is not None
        assert violation.error == UNAUTHORIZED_DELTA
        assert violation.failure_class == "unauthorized"
        assert violation.addresses == (CONNECTOR, SWC)

    def test_every_uncovered_operation_is_named_by_index(self) -> None:
        # The user declines the change as a whole, so the report names all three.
        violation = gate_requested_operations(
            [
                UpdateOperation(address=SWC_DESCRIPTION, value="a"),
                self.REMOVE_CONNECTOR,
                self.REMOVE_SWC,
            ],
            _scope(("update", SWC)),
        )
        assert violation is not None
        assert "operation 1" in violation.message and "operation 2" in violation.message
        assert "operation 0" not in violation.message
        assert violation.addresses == (CONNECTOR, SWC)

    def test_an_exactly_covered_request_passes(self) -> None:
        scope = _scope(("remove", CONNECTOR), ("remove", SWC))
        assert gate_requested_operations([self.REMOVE_CONNECTOR, self.REMOVE_SWC], scope) is None

    def test_an_update_approval_does_not_authorize_a_remove(self) -> None:
        # The operation is part of the key: "fix the description" must not
        # authorize deleting the element.
        scope = _scope(("update", terse_address("swc", "ExampleSWC", "description")))
        assert gate_requested_operations([self.REMOVE_SWC], scope) is not None

    def test_a_remove_approval_does_not_authorize_a_create_at_the_same_address(self) -> None:
        assert gate_requested_operations([CreateOperation(address=SWC, value={})], _scope(("remove", SWC))) is not None

    def test_an_omitted_element_is_the_layer_wildcard(self) -> None:
        scope = _scope(("remove", Address(layer="swc")))
        assert gate_requested_operations([self.REMOVE_SWC], scope) is None

    def test_an_omitted_path_covers_every_change_inside_the_element(self) -> None:
        deep = UpdateOperation(address=terse_address("swc", "ExampleSWC", "memory", {"key": "RAM0"}), value=4096)
        assert gate_requested_operations([deep], _scope(("update", SWC))) is None

    def test_a_path_prefix_covers_and_a_sibling_does_not(self) -> None:
        memory = terse_address("swc", "ExampleSWC", "memory")
        deep = UpdateOperation(address=terse_address("swc", "ExampleSWC", "memory", {"key": "RAM0"}), value=4096)
        assert gate_requested_operations([deep], _scope(("update", memory))) is None
        assert (
            gate_requested_operations([deep], _scope(("update", terse_address("swc", "ExampleSWC", "ports"))))
            is not None
        )

    def test_a_longer_scope_path_does_not_cover_a_shorter_delta(self) -> None:
        # Approving one map entry is not approving the whole map.
        operation = UpdateOperation(address=terse_address("swc", "ExampleSWC", "memory"), value={})
        scope = _scope(("update", terse_address("swc", "ExampleSWC", "memory", {"key": "RAM0"})))
        assert gate_requested_operations([operation], scope) is not None

    def test_a_different_layer_never_covers(self) -> None:
        scope = _scope(("remove", Address(layer="connectors")))
        assert gate_requested_operations([self.REMOVE_SWC], scope) is not None


# Gate 2 — step 5, the authority


class TestGateTwo:
    """Over the delta the staged result actually produced."""

    REMOVED_CONNECTOR = delta_entry("remove", CONNECTOR, before={"name": "Example_to_Consumer"})
    REMOVED_SWC = delta_entry("remove", SWC, before={"name": "ExampleSWC"})

    def test_an_unscoped_run_is_not_gated(self) -> None:
        assert gate_delta([self.REMOVED_SWC], None) is None

    def test_an_empty_delta_is_covered_by_an_empty_scope(self) -> None:
        # The no-op change set is closed upstream by the `touched` rule.
        assert gate_delta([], ()) is None

    def test_an_empty_scope_covers_nothing_and_names_every_entry(self) -> None:
        violation = gate_delta([self.REMOVED_CONNECTOR, self.REMOVED_SWC], ())
        assert violation is not None
        assert violation.error == UNAUTHORIZED_DELTA
        assert violation.addresses == (CONNECTOR, SWC)

    def test_there_is_no_partial_approval(self) -> None:
        # The commit boundary applies the reviewed delta whole or not at all.
        violation = gate_delta([self.REMOVED_CONNECTOR, self.REMOVED_SWC], _scope(("remove", CONNECTOR)))
        assert violation is not None
        assert violation.addresses == (SWC,)

    def test_an_unmatched_scope_entry_is_unused_and_not_an_error(self) -> None:
        # Refusing a change set for doing less than approved protects nothing.
        scope = _scope(("remove", SWC), ("create", terse_address("implementation_types", "uint16")))
        assert gate_delta([self.REMOVED_SWC], scope) is None

    def test_an_exact_nested_address_covers(self) -> None:
        entry = delta_entry(
            "update", terse_address("swc", "ExampleSWC", "memory", {"key": "RAM0"}), before=2048, after=4096
        )
        assert gate_delta([entry], _scope(("update", entry.address))) is None

    def test_a_whole_value_change_needs_both_verbs(self) -> None:
        # A change inside a `whole_value` collection member projects as a remove
        # plus a create, so an `update` approval does not cover it.
        removed = delta_entry("remove", terse_address("swc", "ExampleSWC", "satisfies"))
        created = delta_entry("create", terse_address("swc", "ExampleSWC", "satisfies"))
        update_only = _scope(("update", terse_address("swc", "ExampleSWC", "satisfies")))
        assert gate_delta([removed, created], update_only) is not None
        assert gate_delta([removed, created], update_only + _scope(("remove", removed.address))) is not None
        both = update_only + _scope(("remove", removed.address), ("create", created.address))
        assert gate_delta([removed, created], both) is None


class TestTheGatesAreDeliberatelyAsymmetric:
    """An out-of-scope no-op ``update``: gate 1 refuses it, gate 2 would admit it.

    A no-op update can still rewrite a file not in the writer's form, which the
    commit would refuse as an ``UnexplainedChangeError``; gate 1 refusing first
    names the operation instead. The in-scope and unscoped no-op cases are
    closed upstream by the ``touched`` rule.
    """

    NO_OP = UpdateOperation(address=SWC_DESCRIPTION, value="unchanged")
    OUT_OF_SCOPE = _scope(("update", terse_address("swc", "ExampleSWC", "ports")))

    def test_gate_one_refuses_it(self) -> None:
        violation = gate_requested_operations([self.NO_OP], self.OUT_OF_SCOPE)
        assert violation is not None
        assert violation.addresses == (SWC_DESCRIPTION,)

    def test_gate_two_would_admit_it(self) -> None:
        # A no-op produces no delta entry at all, so gate 2 has nothing to judge.
        assert gate_delta([], self.OUT_OF_SCOPE) is None


# The approval binding


class TestTheApprovalBinding:
    """An approval binds to one change-set id AND one baseline token."""

    DECISION = ApprovalDecision(
        change_set_id="cs-20260816T102241Z-4f19c2", baseline="rev1:9f4c2a7be3d18056", approved=True
    )

    def test_it_binds_to_its_own_change_set_and_baseline(self) -> None:
        self.DECISION.require_binding(self.DECISION.change_set_id, self.DECISION.baseline)
        assert self.DECISION.binds_to(self.DECISION.change_set_id, self.DECISION.baseline)

    def test_another_change_set_is_a_replay(self) -> None:
        with pytest.raises(ApprovalMismatchError, match="binds to one"):
            self.DECISION.require_binding("cs-20260816T102242Z-000000", self.DECISION.baseline)

    def test_a_re_authored_baseline_is_a_replay(self) -> None:
        # A stale change set is never re-based, and its approval goes with it.
        with pytest.raises(ApprovalMismatchError):
            self.DECISION.require_binding(self.DECISION.change_set_id, "rev1:0000000000000000")

    def test_a_declined_decision_is_still_bound(self) -> None:
        declined = ApprovalDecision(self.DECISION.change_set_id, self.DECISION.baseline, approved=False)
        assert declined.binds_to(self.DECISION.change_set_id, self.DECISION.baseline)
        assert declined.approved is False


# The one import boundary, read off the import graph


class TestTheSafetyClassifierIsTheOnlyImport:
    """What ``editing/safety_guard.py`` takes from ``authorization.py``, stated exactly.

    The import is required: the classifier is the one always-on safety-critical
    check, and a fork would be a second, untested copy free to drift.
    """

    #: The classifiers, the types they answer in, and the one error they refuse
    #: with — all this module may take and all it must take; a new classifier
    #: without an edit here would be an unreviewed widening. The layer dispatch
    #: fails closed on a layer with no classifier by raising the classifier's
    #: own error type.
    PERMITTED = frozenset(
        {
            "classify_safety_act",
            "classify_argument_act",
            "classify_allocation_act",
            "classify_trust_act",
            "SafetyChange",
            "SafetyClassificationError",
            "SafetyVerdict",
            "SafetyChangeKind",
        }
    )

    @pytest.fixture(scope="class")
    @staticmethod
    def tree() -> ast.Module:
        return ast.parse(GUARD_MODULE.read_text(encoding="utf-8"))

    @staticmethod
    def _imported_from_the_classifier_module(tree: ast.Module) -> set[str]:
        names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "swcraft_tools.authorization":
                names.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module == "swcraft_tools":
                names.update("swcraft_tools.authorization" for alias in node.names if alias.name == "authorization")
            elif isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names if alias.name == "swcraft_tools.authorization")
        return names

    def test_the_safety_classifier_is_imported_not_forked(self, tree: ast.Module) -> None:
        # Required rather than tolerated: a fork would be an untested copy.
        assert self._imported_from_the_classifier_module(tree) == self.PERMITTED

    def test_the_whole_module_is_imported_wholesale_nowhere(self, tree: ast.Module) -> None:
        # Either wholesale form would satisfy the name check above while making
        # every remaining name reachable as an attribute.
        assert "swcraft_tools.authorization" not in self._imported_from_the_classifier_module(tree)

    def test_the_imported_names_really_resolve(self) -> None:
        # A renamed symbol would leave the AST assertions passing on a stale name.
        for name in self.PERMITTED:
            assert getattr(safety_guard, name, None) is getattr(legacy_authorization, name)

    def test_the_import_scan_sees_every_form_it_claims_to(self, tmp_path: Path) -> None:
        """Positive control: the scan sees all three import forms in a synthetic module."""
        offender = tmp_path / "forked.py"
        offender.write_text(
            "from swcraft_tools.authorization import classify_safety_act\n"
            "import swcraft_tools.authorization\n"
            "from swcraft_tools import authorization\n",
            encoding="utf-8",
        )

        found = self._imported_from_the_classifier_module(ast.parse(offender.read_text(encoding="utf-8")))

        assert found == {"classify_safety_act", "swcraft_tools.authorization"}


# The safety guard: the address predicate


#: Every field a budgeted hardware element declares, off ``schema.py``, so the
#: "another field" cases are the complement of both safety sets over the real
#: model. The ``processor`` declares no safety field and adds nothing.
HARDWARE_BUDGET_FIELDS: frozenset[str] = frozenset(name for model in (Memory, Core) for name in model.model_fields)


class TestTheTriggerAndTheClassifierShareOneFieldSet:
    """The trigger's two field sets equal the classifier's ``_SAFETY_FIELD_ORDER``.

    They are written down twice, so the equality is asserted: a hardware kind
    added on a new field would otherwise never be asked about in the editing
    path. Does **not** say each field is on the right side of the split;
    :class:`TestTheAddressPredicate` asserts each shape.
    """

    def test_the_two_field_sets_are_the_same_set(self) -> None:
        assert SAFETY_FIELDS | SAFETY_MEMBER_FIELDS == set(legacy_authorization._SAFETY_FIELD_ORDER), (
            "the editing trigger and the classifier disagree about which hardware fields are safety-relevant; "
            "a field only the classifier knows about is a weakening the editing path never asks about"
        )

    def test_the_two_shapes_are_disjoint(self) -> None:
        # A field in both would be triggered on a shape the differ never emits for it.
        assert not SAFETY_FIELDS & SAFETY_MEMBER_FIELDS

    def test_every_safety_field_is_a_field_a_budgeted_element_really_has(self) -> None:
        # Both sides could otherwise agree on a name neither model declares.
        assert SAFETY_FIELDS | SAFETY_MEMBER_FIELDS <= HARDWARE_BUDGET_FIELDS

    def test_accessible_is_the_member_shaped_safety_field(self) -> None:
        """`accessible` is member-shaped, not in `SAFETY_FIELDS`.

        The differ emits an admission as a `create` at the member's address; in
        `SAFETY_FIELDS` it would classify reorderings and miss every widening.
        """
        assert "accessible" in HARDWARE_BUDGET_FIELDS
        assert "accessible" in SAFETY_MEMBER_FIELDS
        assert "accessible" not in SAFETY_FIELDS
        assert not is_safety_relevant("update", terse_address(HARDWARE_LAYER, "RAM0", "accessible"))
        assert is_safety_relevant("create", ACCESSIBLE_MEMBER)


class TestTheAddressPredicate:
    """The classifier's two call names, re-expressed over addresses."""

    @pytest.mark.parametrize("field", sorted(set(legacy_authorization._SAFETY_FIELD_ORDER) - SAFETY_MEMBER_FIELDS))
    def test_an_update_entering_a_safety_field_fires(self, field: str) -> None:
        # Over the classifier's table, never `SAFETY_FIELDS`, which would be a
        # tautology. The list-shaped fields are subtracted: an `update` at the
        # list is a reordering, which weakens nothing.
        assert is_safety_relevant("update", terse_address(HARDWARE_LAYER, "RAM0", field))

    @pytest.mark.parametrize("field", sorted(SAFETY_MEMBER_FIELDS))
    def test_a_create_at_a_member_of_a_list_shaped_safety_field_fires(self, field: str) -> None:
        assert is_safety_relevant("create", terse_address(HARDWARE_LAYER, "RAM0", field, {"member": "CORE1"}))

    @pytest.mark.parametrize("field", sorted(SAFETY_MEMBER_FIELDS))
    def test_a_remove_at_that_member_does_not(self, field: str) -> None:
        # Withdrawing a core can only make `hardware.unreachable-memory` refuse
        # more: a tightening, read off the operation.
        assert not is_safety_relevant("remove", terse_address(HARDWARE_LAYER, "RAM0", field, {"member": "CORE0"}))

    @pytest.mark.parametrize("field", sorted(SAFETY_MEMBER_FIELDS))
    def test_an_update_at_the_list_itself_does_not(self, field: str) -> None:
        # The reordering shape.
        assert not is_safety_relevant("update", terse_address(HARDWARE_LAYER, "RAM0", field))

    @pytest.mark.parametrize("field", sorted(SAFETY_FIELDS))
    def test_a_create_at_a_member_of_a_scalar_safety_field_does_not(self, field: str) -> None:
        # The member branch is keyed on the field, not on the path's shape.
        assert not is_safety_relevant("create", terse_address(HARDWARE_LAYER, "RAM0", field, {"member": "0.9"}))

    def test_a_remove_of_a_resource_fires(self) -> None:
        assert is_safety_relevant("remove", terse_address(HARDWARE_LAYER, "RAM0"))

    @pytest.mark.parametrize("field", sorted(HARDWARE_BUDGET_FIELDS - SAFETY_FIELDS - SAFETY_MEMBER_FIELDS))
    def test_an_update_of_another_field_does_not(self, field: str) -> None:
        # Both safety sets are subtracted.
        assert not is_safety_relevant("update", terse_address(HARDWARE_LAYER, "RAM0", field))

    def test_a_create_of_an_element_never_fires(self) -> None:
        # Declaring a resource adds a check. A `create` at a member of a
        # list-shaped safety field fires; at the element address it does not.
        assert not is_safety_relevant("create", terse_address(HARDWARE_LAYER, "NewPool"))

    def test_a_layer_outside_the_table_never_fires(self) -> None:
        """A layer outside :data:`_LAYER_BRANCHES` never fires, in the two operations that fire elsewhere."""
        assert not is_safety_relevant("remove", CONNECTOR)
        assert not is_safety_relevant("create", CONNECTOR)
        assert not is_safety_relevant("update", terse_address("connectors", "Example_to_Consumer", "description"))

    def test_a_field_no_branch_reads_never_fires_in_a_layer_that_has_one(self) -> None:
        # `tasks` IS in the table; `threshold` is not one of its argument fields.
        assert not is_safety_relevant("update", terse_address("tasks", "Task_10ms", "threshold"))

    def test_a_layer_wide_address_never_fires(self) -> None:
        # A delta entry never omits `element`, and a classification needs a resource to name.
        assert not is_safety_relevant("remove", Address(layer=HARDWARE_LAYER))

    def test_a_remove_inside_a_resource_is_not_a_removal_of_it(self) -> None:
        assert not is_safety_relevant("remove", terse_address(HARDWARE_LAYER, "RAM0", "threshold"))


class TestTheCompositionEditsAreNotWeakenings:
    """Composition edits narrow what is wired and widen no permission, so none is a weakening.

    A weakening makes a check that refused a model stop refusing it; every
    composition rule can only refuse more after these. Asserted, because an
    absent branch is what a later widening would silently fill in.

    **Does not reach** whether the edit is a good idea: ``check-model`` and the
    validation passes say that.
    """

    MEMBER = terse_address("compositions", "Root", "members", {"member": "sensor"})
    DELEGATION = terse_address("compositions", "Root", "delegations", {"member": "dSpeed"})
    MEMBER_TYPE = terse_address("compositions", "Root", "members", {"member": "sensor"}, "type")

    def test_removing_a_member_is_not_a_weakening(self) -> None:
        assert not is_safety_relevant("remove", self.MEMBER)

    def test_removing_a_delegation_is_not_a_weakening(self) -> None:
        assert not is_safety_relevant("remove", self.DELEGATION)

    def test_retargeting_a_members_type_is_not_a_weakening(self) -> None:
        assert not is_safety_relevant("update", self.MEMBER_TYPE)

    def test_removing_the_whole_composition_is_not_a_weakening_either(self) -> None:
        # A `remove` at `{hardware, <name>}` fires: the layer decides, not the address shape.
        assert not is_safety_relevant("remove", terse_address("compositions", "Root"))

    def test_the_classifier_answers_the_delete_rather_than_raising(self) -> None:
        """The classifier answers a composition delete with an empty verdict, not a raise.

        Without the ``DELETE_ELEMENT_LAYERS`` row it raises ``SafetyClassificationError``.
        """
        verdict = legacy_authorization.classify_safety_act(
            "delete_element", {"element_type": "composition", "name": "Root"}, ()
        )

        assert verdict.changes == ()
        assert verdict.is_safety_act is False

    def test_a_composition_declares_none_of_the_fields_the_classifier_compares(self) -> None:
        """A composition declares no safety field, so the answers above are structural."""
        declared = set(Composition.model_fields)

        assert declared & (set(SAFETY_FIELDS) | set(SAFETY_MEMBER_FIELDS)) == set()


class TestTheMappingEditsAreNotWeakenings:
    """Mapping edits are no safety act: a mapping is about generated code, and no safety rule reads it.

    **Does not reach** whether the edit is a good idea: pass D refuses a change
    set leaving ``rule:data-type.application-type-unmapped`` standing.
    """

    SET = terse_address("mapping_sets", "PhysicalTypes")
    PAIR = terse_address("mapping_sets", "PhysicalTypes", "maps", {"member": "Speed_Kph"})
    PAIR_TARGET = terse_address("mapping_sets", "PhysicalTypes", "maps", {"member": "Speed_Kph"}, "implementation")
    SWC_MAPPINGS = terse_address("swc", "ExampleSWC", "data_type_mappings")
    SWC_MAPPING_ENTRY = terse_address("swc", "ExampleSWC", "data_type_mappings", {"member": "PhysicalTypes"})

    @pytest.mark.parametrize(
        ("operation", "address"),
        [
            ("create", SET),
            ("remove", SET),
            ("create", PAIR),
            ("remove", PAIR),
            ("update", PAIR_TARGET),
            ("update", SWC_MAPPINGS),
            ("create", SWC_MAPPING_ENTRY),
            ("remove", SWC_MAPPING_ENTRY),
        ],
    )
    def test_no_mapping_edit_is_safety_relevant(self, operation: str, address: Address) -> None:
        assert not is_safety_relevant(operation, address)

    def test_the_layer_is_what_decides_it_and_not_the_address_shape(self) -> None:
        """A ``remove`` at ``{hardware, <name>}`` fires; at ``{mapping_sets, <name>}`` the layer declines."""
        assert is_safety_relevant("remove", terse_address("hardware", "RAM0"))
        assert not is_safety_relevant("remove", self.SET)

    def test_no_field_of_either_new_kind_is_a_safety_field(self) -> None:
        """Neither the set, a pair nor the component's list declares a safety field."""
        safety = set(SAFETY_FIELDS) | set(SAFETY_MEMBER_FIELDS)
        declared = set(MappingSet.model_fields) | set(DataTypeMap.model_fields) | {"data_type_mappings"}

        assert declared & safety == set()


class TestEveryLevelIsClassifiedWhenItDropsAndNotOtherwise:
    """A level a bearer declares is classified when it drops, and not otherwise.

    A weakening makes a check that refused a model stop refusing it:

    * **lowering a component's level, or raising a requirement's**, can only make
      ``rule:safety.component-below-requirements`` refuse more (where a linked requirement
      declares a level), and pass D refuses a change set leaving such a finding standing;
    * **raising a component's level** closes the finding by strengthening it;
    * **lowering a requirement's level**, or removing a ``satisfies`` member,
      weakens the allocation: ``LOWER_ALLOCATION``.

    The component is a bearer too: other safety rules read its effective level,
    so a declaration the requirements hold up is no drop when withdrawn.

    **Does not reach** whether a level is *right*.
    """

    SWC_ASIL = terse_address("swc", "ExampleSWC", "asil")
    REQUIREMENT_ASIL = terse_address("requirements", "REQ_EXAMPLE_001", "asil")

    @pytest.mark.parametrize("operation", ["create", "remove"])
    def test_neither_other_verb_at_a_components_level_fires_the_predicate(self, operation: str) -> None:
        """A ``create`` (a first declaration) or ``remove`` at a component's level does not fire.

        Clearing a scalar is an ``update`` to ``None``, never a ``remove``.
        """
        assert not is_safety_relevant(operation, self.SWC_ASIL)

    def test_an_update_at_a_components_level_fires_the_predicate(self) -> None:
        assert is_safety_relevant("update", self.SWC_ASIL)

    @pytest.mark.parametrize("operation", ["create", "remove"])
    def test_only_an_update_at_a_requirements_level_fires_the_predicate(self, operation: str) -> None:
        """A ``create`` or ``remove`` at a requirement's level does not fire; an ``update`` does.

        A first declaration can only make the rule refuse more; clearing is an
        ``update`` to ``None``.
        """
        assert not is_safety_relevant(operation, self.REQUIREMENT_ASIL)

    def test_an_update_at_a_requirements_level_fires_the_predicate(self) -> None:
        assert is_safety_relevant("update", self.REQUIREMENT_ASIL)

    def test_removing_the_bearer_whole_fires_in_every_layer_that_has_one(self) -> None:
        """Removing a bearer whole fires in every bearer-carrying layer: same outcome as its level cleared.

        Firing is not a verdict: :class:`TestRemovingABearerWholeWithdrawsWhatItCarried`
        holds what each removal withdraws.
        """
        for layer, element in (
            ("requirements", "REQ_EXAMPLE_001"),
            ("swc", "ExampleSWC"),
            ("tasks", "Task_10ms"),
            ("interfaces", "ISpeed"),
        ):
            assert is_safety_relevant("remove", terse_address(layer, element)), layer
        # A layer with no bearer in it stays outside, in the same operation.
        assert not is_safety_relevant("remove", CONNECTOR)

    def test_an_unlevelled_requirement_removed_whole_is_no_weakening(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        """An unlevelled requirement removed whole withdraws nothing, so it is no weakening.

        Otherwise every requirement deletion on a project without ASIL would ask
        a second review question. The baseline holds the requirement and the
        component, because the removal runs the unlink's maximum test, which
        resolves both.
        """
        removed = terse_address("requirements", "REQ_1")
        levelled = [delta_entry("remove", removed, before={"id": "REQ_1", "asil": "D"})]
        unlevelled = [delta_entry("remove", removed, before={"id": "REQ_1"})]
        linked = [baseline_component("Ctl", satisfies=["REQ_1@1"])]
        held = baseline_snapshot(hardware, swcs=linked, requirements=[baseline_requirement("REQ_1", asil="D")])
        unadopted = baseline_snapshot(hardware, swcs=linked, requirements=[baseline_requirement("REQ_1")])

        gone = baseline_snapshot(hardware, swcs=linked)

        assert safety_verdict(levelled, held, staged=gone).is_safety_act is True
        assert safety_verdict(unlevelled, unadopted, staged=gone).is_safety_act is False

    @pytest.mark.parametrize(
        ("before", "after", "weakens"),
        [("D", "QM", True), ("QM", "D", False), (None, "D", False), ("D", None, True)],
        ids=["lowered", "raised", "first-declaration", "cleared"],
    )
    def test_a_components_own_level_is_classified_when_it_DROPS(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
        before: str | None,
        after: str | None,
        weakens: bool,
    ) -> None:
        """The classifier, over a delta carrying the values, in every direction of a component's level.

        Nothing allocates a level to ``ExampleSWC`` here, so a cleared
        declaration is a drop.
        """
        delta = [delta_entry("update", self.SWC_ASIL, before=before, after=after)]

        verdict = safety_verdict(
            delta,
            baseline_snapshot(hardware, swcs=[baseline_component("ExampleSWC", asil=before)]),
            staged=baseline_snapshot(hardware, swcs=[baseline_component("ExampleSWC", asil=after)]),
        )

        assert verdict.is_safety_act is weakens
        if weakens:
            (change,) = verdict.changes
            assert change.kind is legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION
            assert change.resource == "ExampleSWC"

    @pytest.mark.parametrize(
        ("allocated", "weakens"),
        [("D", False), ("A", True)],
        ids=["the-requirements-hold-it-up", "the-requirements-are-lower"],
    )
    def test_withdrawing_a_components_declaration_is_measured_against_what_it_would_derive(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
        allocated: str,
        weakens: bool,
    ) -> None:
        """``D`` -> nothing is a drop only where nothing holds the level up.

        Under an ASIL-``D`` requirement the component derives ``D`` and is rated
        as in the baseline.
        """
        requirement = baseline_requirement("REQ_1", asil=allocated)
        baseline = baseline_snapshot(
            hardware,
            swcs=[baseline_component("ExampleSWC", asil="D", satisfies=["REQ_1@1"])],
            requirements=[requirement],
        )
        staged = baseline_snapshot(
            hardware, swcs=[baseline_component("ExampleSWC", satisfies=["REQ_1@1"])], requirements=[requirement]
        )
        delta = [delta_entry("update", self.SWC_ASIL, before="D", after=None)]

        assert safety_verdict(delta, baseline, staged=staged).is_safety_act is weakens

    @pytest.mark.parametrize(
        ("before", "after", "weakens"),
        [("D", "QM", True), ("D", None, True), ("QM", "D", False), (None, "D", False)],
        ids=["lowered", "cleared", "raised", "first-declaration"],
    )
    def test_a_requirements_level_is_classified_when_it_DROPS_and_not_otherwise(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
        before: str | None,
        after: str | None,
        weakens: bool,
    ) -> None:
        """The same four directions on the requirement, where two of them are acts."""
        delta = [delta_entry("update", self.REQUIREMENT_ASIL, before=before, after=after)]

        verdict = safety_verdict(
            delta,
            baseline_snapshot(
                hardware,
                swcs=[baseline_component("Ctl", satisfies=["REQ_EXAMPLE_001@1"])],
                requirements=[baseline_requirement("REQ_EXAMPLE_001", asil=before)],
            ),
            staged=baseline_snapshot(
                hardware,
                swcs=[baseline_component("Ctl", satisfies=["REQ_EXAMPLE_001@1"])],
                requirements=[baseline_requirement("REQ_EXAMPLE_001", asil=after)],
            ),
        )

        assert verdict.is_safety_act is weakens
        if weakens:
            (change,) = verdict.changes
            assert change.kind is legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION
            assert change.resource == "REQ_EXAMPLE_001"
            assert (change.old, change.new) == (before, after)

    def test_lowering_a_requirement_closes_the_finding_and_is_classified_as_a_lowered_allocation(
        self,
        tmp_path: Path,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
    ) -> None:
        """Lowering a requirement under two `QM` components ends two findings, and is classified.

        The rule's direction lives in the counterparty, which the value cases
        above never move. Both halves are asserted: the rule stops refusing,
        and the classifier answers a lowered allocation.
        """
        from swcraft_tools.validator import check_component_asil

        model_root = tmp_path / "model"
        for name in ("Ctl", "Mon"):
            path = model_root / "swc" / "group" / f"{name}.yaml"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                yaml.safe_dump(
                    {"name": name, "type": "application", "asil": "QM", "satisfies": ["REQ_1@1"]}, sort_keys=False
                ),
                encoding="utf-8",
                newline="\n",
            )
        requirement = model_root / "requirements" / "REQ_1.yaml"
        requirement.parent.mkdir(parents=True, exist_ok=True)

        def write_requirement(level: str) -> None:
            requirement.write_text(
                yaml.safe_dump(
                    {
                        "id": "REQ_1",
                        "title": "REQ_1 title",
                        "description": "The system shall satisfy REQ_1.",
                        "version": 1,
                        "source": "architecture",
                        "asil": level,
                    },
                    sort_keys=False,
                ),
                encoding="utf-8",
                newline="\n",
            )

        write_requirement("D")
        before = [r for r in check_component_asil(str(model_root)).records if r.rule == RULE_BELOW_REQUIREMENTS]
        write_requirement("QM")
        after = [r for r in check_component_asil(str(model_root)).records if r.rule == RULE_BELOW_REQUIREMENTS]

        assert len(before) == 2, [record.message for record in before]
        assert after == []

        # The components' effective level does not move; what drops is the
        # maximum allocated to them, which the rule compares a declaration against.
        components = [
            baseline_component("Ctl", asil="QM", satisfies=["REQ_1@1"]),
            baseline_component("Mon", asil="QM", satisfies=["REQ_1@1"]),
        ]
        verdict = safety_verdict(
            [delta_entry("update", terse_address("requirements", "REQ_1", "asil"), before="D", after="QM")],
            baseline_snapshot(hardware, swcs=components, requirements=[baseline_requirement("REQ_1", asil="D")]),
            staged=baseline_snapshot(
                hardware, swcs=components, requirements=[baseline_requirement("REQ_1", asil="QM")]
            ),
        )

        (change,) = verdict.changes
        assert change.kind is legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION
        assert change.resource == "REQ_1"
        assert (change.old, change.new) == ("D", "QM")
        assert verdict.is_safety_act is True

    def test_removing_a_satisfies_member_is_the_one_classified_removal_inside_an_element(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
    ) -> None:
        """Removing a ``satisfies`` member is the one classified removal inside an element.

        It withdraws an allocation, so it is keyed on the field; every other
        removal inside an element narrows.
        """
        removed = terse_address("swc", "Ctl", "satisfies", {"member": "REQ_1@1"})
        kept = terse_address("swc", "Ctl", "description")

        assert is_safety_relevant("remove", removed)
        assert not is_safety_relevant("remove", kept)
        assert not is_safety_relevant("remove", terse_address("requirements", "REQ_1", "description"))
        assert not is_safety_relevant("create", removed), "admitting a link allocates MORE"

        baseline = baseline_snapshot(
            hardware,
            requirements=[baseline_requirement("REQ_1", asil="D")],
            swcs=[baseline_component("Ctl", satisfies=["REQ_1@1"])],
        )
        staged = baseline_snapshot(
            hardware, requirements=[baseline_requirement("REQ_1", asil="D")], swcs=[baseline_component("Ctl")]
        )
        (change,) = safety_verdict([delta_entry("remove", removed, before="REQ_1@1")], baseline, staged=staged).changes

        assert change.kind is legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION
        assert (change.resource, change.field, change.old, change.new) == ("Ctl", "satisfies", "REQ_1@1", None)

    @pytest.mark.parametrize(
        ("allocated", "weakens"),
        [("D", True), (None, False)],
        ids=["levelled", "unlevelled"],
    )
    def test_an_unlink_is_measured_against_the_requirements_own_level(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
        allocated: str | None,
        weakens: bool,
    ) -> None:
        """An unlevelled requirement allocates nothing, so unlinking one takes nothing.

        An unlink on a project without ASIL raises no second review question
        naming a level the requirement does not have.
        """
        removed = terse_address("swc", "Ctl", "satisfies", {"member": "REQ_1@1"})
        baseline = baseline_snapshot(
            hardware,
            requirements=[baseline_requirement("REQ_1", asil=allocated)],
            swcs=[baseline_component("Ctl", satisfies=["REQ_1@1"])],
        )
        staged = baseline_snapshot(
            hardware, requirements=[baseline_requirement("REQ_1", asil=allocated)], swcs=[baseline_component("Ctl")]
        )

        assert (
            safety_verdict([delta_entry("remove", removed, before="REQ_1@1")], baseline, staged=staged).is_safety_act
            is weakens
        )

    def test_a_requirement_the_baseline_does_not_carry_allocates_nothing(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        """A requirement absent from the baseline allocates nothing: an answer, not a raise.

        Fail-closed stops at ``hardware``, whose classifier needs the element's
        current values.
        """
        removed = terse_address("swc", "Ctl", "satisfies", {"member": "REQ_ABSENT@1"})
        neither = baseline_snapshot(hardware, swcs=[baseline_component("Ctl", satisfies=["REQ_ABSENT@1"])])

        assert (
            safety_verdict([delta_entry("remove", removed, before="REQ_ABSENT@1")], neither, staged=neither).changes
            == ()
        )

    def test_neither_kind_declares_a_field_the_classifier_compares(self) -> None:
        """Neither a component nor a requirement declares a budget safety field; ``asil`` is an allocation field."""
        assert "asil" in SWComponent.model_fields
        assert "asil" in Requirement.model_fields
        assert "asil" not in (set(SAFETY_FIELDS) | set(SAFETY_MEMBER_FIELDS))
        for model in (SWComponent, Requirement):
            assert set(model.model_fields) & (set(SAFETY_FIELDS) | set(SAFETY_MEMBER_FIELDS)) == set()

    def test_the_budget_guard_sets_are_unmoved_by_the_asil_fields(self) -> None:
        """The hardware guard's two field sets hold no ``asil`` field.

        ``asil_capability`` is the level a core or memory may host (ISO 26262-1's
        *ASIL capability*), not the level a bearer carries.
        """
        assert set(SAFETY_FIELDS) == {"threshold", "size", "enforcement", "asil_capability"}
        assert "asil" not in SAFETY_FIELDS
        assert set(SAFETY_MEMBER_FIELDS) == {"accessible"}


# Safety-guard parity: the trigger against the classifier it feeds


class Candidate:
    """One change, spelled both ways: as a classifier call and as a delta.

    ``weakening`` and ``tightening`` are its two directions, so the trigger
    question needs no statement of which direction weakens.
    """

    def __init__(
        self,
        label: str,
        tool: str,
        weakening_args: dict[str, Any],
        tightening_args: dict[str, Any],
        weakening_delta: list[DeltaEntry],
        tightening_delta: list[DeltaEntry],
    ) -> None:
        self.label = label
        self.tool = tool
        self.weakening_args = weakening_args
        self.tightening_args = tightening_args
        self.weakening_delta = weakening_delta
        self.tightening_delta = tightening_delta

    def __repr__(self) -> str:  # pragma: no cover - pytest ids only
        return self.label


def _resource_update(name: str, field: str, before: Any, after: Any) -> list[DeltaEntry]:
    return [delta_entry("update", terse_address(HARDWARE_LAYER, name, field), before=before, after=after)]


def _member_change(name: str, field: str, before: list[str], after: list[str]) -> list[DeltaEntry]:
    """The entries the differ emits for a ``whole_value`` list: one per member out, then in.

    A member is addressed by its own value; a departure is a ``remove``, an
    admission a ``create``. :class:`TestTheAdmissionsDeltaShape` holds this to
    the projection.
    """
    entries = [
        delta_entry("remove", terse_address(HARDWARE_LAYER, name, field, {"member": member}), before=member)
        for member in before
        if member not in after
    ]
    entries.extend(
        delta_entry("create", terse_address(HARDWARE_LAYER, name, field, {"member": member}), after=member)
        for member in after
        if member not in before
    )
    return entries


#: Per safety field, the ``(resource, baseline, weakening, tightening)`` rows the
#: candidates are generated from, keyed by field so a new field fails
#: :meth:`TestSafetyGuardParity.test_every_safety_field_has_candidate_rows` by
#: name. ``size`` has one row (a ``core`` has no size); ``accessible`` one (only
#: a ``memory`` declares it), narrowing to the empty list from one core. A
#: cleared ``asil_capability`` refuses nothing, so ``None`` is a weakening.
SAFETY_FIELD_ROWS: dict[str, tuple[tuple[str, Any, Any, Any], ...]] = {
    "threshold": (("RAM0", 0.8, 0.95, 0.5), ("CORE0", 0.7, 0.95, 0.4)),
    "size": (("RAM0", 262144, 524288, 131072),),
    "enforcement": (("RAM0", "strict", "advisory", "strict"), ("CORE0", "strict", "advisory", "strict")),
    "accessible": (("RAM0", ["CORE0"], ["CORE0", "CORE1"], []),),
    "asil_capability": (("CORE0", "B", "D", "A"), ("RAM0", "B", None, "QM")),
}


def _safety_field_candidates() -> list[Candidate]:
    """One candidate per ``(safety field, resource)`` row, driven by ``_SAFETY_FIELD_ORDER``.

    A field with no row yields no candidate; the row test reports it by name.
    """
    candidates: list[Candidate] = []
    for field in legacy_authorization._SAFETY_FIELD_ORDER:
        rows = SAFETY_FIELD_ROWS.get(field, ())
        # The builder follows the field's shape, read off `SAFETY_MEMBER_FIELDS`.
        build = _member_change if field in SAFETY_MEMBER_FIELDS else _resource_update
        for resource, baseline, weakening, tightening in rows:
            candidates.append(
                Candidate(
                    f"{resource}-{field}",
                    "update_resource",
                    {"name": resource, field: weakening},
                    {"name": resource, field: tightening},
                    build(resource, field, baseline, weakening),
                    build(resource, field, baseline, tightening),
                )
            )
    return candidates


#: Every axis the trigger could get wrong: each safety field on each budgeted
#: kind (generated), a non-safety field of a memory, a removal of a memory, of a
#: core, of the processor and of something else, and a create.
CANDIDATES = [
    *_safety_field_candidates(),
    Candidate(
        "memory-description",
        "update_resource",
        {"name": "RAM0", "description": "changed"},
        {"name": "RAM0", "description": "reverted"},
        _resource_update("RAM0", "description", "old", "changed"),
        _resource_update("RAM0", "description", "old", "reverted"),
    ),
    Candidate(
        "remove-memory",
        "delete_element",
        {"element_type": "hardware", "name": "RAM0"},
        {"element_type": "hardware", "name": "RAM0"},
        [delta_entry("remove", terse_address(HARDWARE_LAYER, "RAM0"), before={"name": "RAM0"})],
        [delta_entry("remove", terse_address(HARDWARE_LAYER, "RAM0"), before={"name": "RAM0"})],
    ),
    Candidate(
        "remove-core",
        "delete_element",
        {"element_type": "hardware", "name": "CORE0"},
        {"element_type": "hardware", "name": "CORE0"},
        [delta_entry("remove", terse_address(HARDWARE_LAYER, "CORE0"), before={"name": "CORE0"})],
        [delta_entry("remove", terse_address(HARDWARE_LAYER, "CORE0"), before={"name": "CORE0"})],
    ),
    # A processor carries no budget. The predicate fires on it (an address has
    # no kind) and the classifier answers an empty verdict: the one row where
    # the two readings of "fires" disagree, asserted separately below.
    Candidate(
        "remove-processor",
        "delete_element",
        {"element_type": "hardware", "name": "CPU"},
        {"element_type": "hardware", "name": "CPU"},
        [delta_entry("remove", terse_address(HARDWARE_LAYER, "CPU"), before={"name": "CPU"})],
        [delta_entry("remove", terse_address(HARDWARE_LAYER, "CPU"), before={"name": "CPU"})],
    ),
    Candidate(
        "remove-swc",
        "delete_element",
        {"element_type": "swc", "name": "ExampleSWC"},
        {"element_type": "swc", "name": "ExampleSWC"},
        [delta_entry("remove", SWC, before={"name": "ExampleSWC"})],
        [delta_entry("remove", SWC, before={"name": "ExampleSWC"})],
    ),
    Candidate(
        "create-memory",
        "add_resource",
        {"name": "ROM", "kind": "memory", "size": 4096, "threshold": 0.9},
        {"name": "ROM", "kind": "memory", "size": 4096, "threshold": 0.1},
        [delta_entry("create", terse_address(HARDWARE_LAYER, "ROM"), after={"name": "ROM"})],
        [delta_entry("create", terse_address(HARDWARE_LAYER, "ROM"), after={"name": "ROM"})],
    ),
    Candidate(
        "update-unrelated-element",
        "set_swc_description",
        {"name": "ExampleSWC", "description": "changed"},
        {"name": "ExampleSWC", "description": "reverted"},
        [delta_entry("update", SWC_DESCRIPTION, before="old", after="changed")],
        [delta_entry("update", SWC_DESCRIPTION, before="old", after="reverted")],
    ),
]


class TestSafetyGuardParity:
    """The trigger fires on exactly what the classifier classifies, both ways.

    * **trigger parity** — some direction of a change yields a non-empty verdict
      exactly when the address predicate fires on it;
    * **verdict parity** — the delta route and the call route produce the same
      ``SafetyChange`` tuple, so the directions are the imported ones.
    """

    @staticmethod
    def _classifier_fires(candidate: Candidate, hardware: tuple[Hardware, ...]) -> bool:  # noqa: F811 - the imported fixture
        return any(
            legacy_authorization.classify_safety_act(candidate.tool, args, hardware).is_safety_act
            for args in (candidate.weakening_args, candidate.tightening_args)
        )

    @staticmethod
    def _predicate_fires(delta: list[DeltaEntry]) -> bool:
        return any(is_safety_relevant(entry.operation, entry.address) for entry in delta)

    #: The candidates where the two readings of "fires" disagree, named so each
    #: is a row, not a hole in the claim. ``remove-processor``: an address has no
    #: kind, and the classifier finds no budget. ``remove-swc``: a component
    #: removed whole may withdraw a level, but ``classify_safety_act`` is the
    #: hardware classifier; this row's ``before`` carries no level and no port,
    #: so the guard answers empty too.
    PREDICATE_FIRES_WITHOUT_A_VERDICT = {"remove-processor", "remove-swc"}

    @pytest.mark.parametrize("candidate", CANDIDATES, ids=lambda c: c.label)
    def test_trigger_parity(self, candidate: Candidate, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        classifier = self._classifier_fires(candidate, hardware)
        predicate = self._predicate_fires(candidate.weakening_delta)
        if candidate.label in self.PREDICATE_FIRES_WITHOUT_A_VERDICT:
            assert predicate and not classifier, (
                f"{candidate.label}: this row exists because the predicate fires and the classifier "
                "returns an empty verdict; if either half changed, the exception is no longer one"
            )
            return
        assert predicate == classifier, (
            f"{candidate.label}: the address predicate says {predicate} and the classifier says "
            f"{classifier}. The trigger must not drift from the classifier it feeds."
        )

    def test_the_exceptions_are_the_reads_this_classifier_cannot_make(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        """Firing is not a verdict: the two exception rows yield no weakening through :func:`safety_verdict`.

        The predicate is address-shaped and reads no model, so "worth
        classifying" is wider than "weakens something".
        """
        exceptions = {
            c.label
            for c in CANDIDATES
            if self._predicate_fires(c.weakening_delta) and not self._classifier_fires(c, hardware)
        }
        assert exceptions == self.PREDICATE_FIRES_WITHOUT_A_VERDICT
        for candidate in CANDIDATES:
            if candidate.label in self.PREDICATE_FIRES_WITHOUT_A_VERDICT:
                assert (
                    safety_verdict(
                        candidate.weakening_delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)
                    ).changes
                    == ()
                ), candidate.label

    #: Candidates whose direction is in the operation: a list member is admitted
    #: by a ``create`` and withdrawn by a ``remove``. A scalar field's directions
    #: are both an ``update``, which only the classifier tells apart.
    DIRECTION_IS_IN_THE_OPERATION = {f"RAM0-{field}" for field in SAFETY_MEMBER_FIELDS}

    @pytest.mark.parametrize("candidate", CANDIDATES, ids=lambda c: c.label)
    def test_the_predicate_is_direction_independent(self, candidate: Candidate) -> None:
        # The predicate asks "is this worth classifying", not "does this weaken".
        if candidate.label in self.DIRECTION_IS_IN_THE_OPERATION:
            assert self._predicate_fires(candidate.weakening_delta), (
                f"{candidate.label}: an admitted member is the widening, and the predicate must fire on it"
            )
            assert not self._predicate_fires(candidate.tightening_delta), (
                f"{candidate.label}: a withdrawn member is a tightening, and the predicate reads that "
                "off the operation rather than asking the classifier"
            )
            return
        assert self._predicate_fires(candidate.weakening_delta) == self._predicate_fires(candidate.tightening_delta)

    def test_every_member_shaped_candidate_is_declared_asymmetric(self) -> None:
        labels = {c.label for c in CANDIDATES}
        assert self.DIRECTION_IS_IN_THE_OPERATION <= labels
        assert self.DIRECTION_IS_IN_THE_OPERATION == {
            c.label for c in CANDIDATES if c.label.rsplit("-", 1)[1] in SAFETY_MEMBER_FIELDS
        }

    @pytest.mark.parametrize("candidate", CANDIDATES, ids=lambda c: c.label)
    @pytest.mark.parametrize("direction", ["weakening", "tightening"])
    def test_verdict_parity(self, candidate: Candidate, direction: str, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        args = getattr(candidate, f"{direction}_args")
        delta = getattr(candidate, f"{direction}_delta")
        expected = legacy_authorization.classify_safety_act(candidate.tool, args, hardware).changes
        assert (
            safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes == expected
        )

    def test_every_safety_field_has_candidate_rows(self) -> None:
        assert set(SAFETY_FIELD_ROWS) == set(legacy_authorization._SAFETY_FIELD_ORDER), (
            "a safety field has no candidate row, so no parity case exercises it"
        )
        exercised = {label.split("-", 1)[1] for label in (c.label for c in CANDIDATES if c.tool == "update_resource")}
        assert set(legacy_authorization._SAFETY_FIELD_ORDER) <= exercised

    def test_at_least_one_candidate_fires_and_one_does_not(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        # Otherwise parity would hold for a predicate answering a constant.
        fires = {c.label for c in CANDIDATES if self._classifier_fires(c, hardware)}
        assert fires and fires != {c.label for c in CANDIDATES}


class TestTheActsOverTheHardwareLayer:
    """Each hardware weakening kind, named: parity would pass if both routes agreed on a wrong kind.

    `WEAKEN_ENFORCEMENT` is asserted by kind in `test_authorization_safety.py`.
    """

    def test_raising_a_cores_threshold_is_a_raise_threshold(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        delta = _resource_update("CORE0", "threshold", 0.7, 0.9)
        (change,) = safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes
        assert change.kind is legacy_authorization.SafetyChangeKind.RAISE_THRESHOLD
        assert (change.resource, change.field, change.old, change.new) == ("CORE0", "threshold", 0.7, 0.9)

    def test_enlarging_a_memorys_size_is_an_enlarge_pool(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        delta = _resource_update("RAM0", "size", 262144, 524288)
        (change,) = safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes
        assert change.kind is legacy_authorization.SafetyChangeKind.ENLARGE_POOL
        assert (change.resource, change.field, change.old, change.new) == ("RAM0", "size", 262144, 524288)

    def test_removing_a_memory_is_a_delete_resource(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        delta = [delta_entry("remove", terse_address(HARDWARE_LAYER, "RAM0"), before={"name": "RAM0"})]
        (change,) = safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes
        assert change.kind is legacy_authorization.SafetyChangeKind.DELETE_RESOURCE
        # A rated element's removal takes its capability with it, named last.
        assert change.old == "kind=memory, size=262144, threshold=0.8, enforcement=strict, asil_capability=B"

    def test_admitting_a_core_to_a_memorys_accessible_list_is_a_widen_access(self, project: Path) -> None:  # noqa: F811 - the imported fixture
        """Admitting a core makes `hardware.unreachable-memory` stop refusing, so it is a weakening.

        Run over the delta `editing/delta.py` really produces; a narrowing is not
        an act.
        """
        widening, baseline = _ram0_delta(project, _accessible("CORE0", "CORE1"))
        (change,) = safety_verdict(widening, baseline, staged=baseline).changes
        assert change.kind is legacy_authorization.SafetyChangeKind.WIDEN_ACCESS
        assert (change.resource, change.field) == ("RAM0", "accessible")
        assert (change.old, change.new) == (["CORE0"], ["CORE0", "CORE1"])
        assert change.describe().startswith("hardware element 'RAM0': accessible admits CORE1 — ")

    def test_withdrawing_a_core_from_it_is_not(self, project: Path) -> None:  # noqa: F811 - the imported fixture
        """Withdrawing a core can only make `hardware.unreachable-memory` refuse more."""
        narrowing, baseline = _ram0_delta(
            project,
            _accessible("CORE0"),
            prepare=_accessible("CORE0", "CORE1"),
        )
        assert [entry.operation for entry in narrowing] == ["remove"]
        assert not any(is_safety_relevant(entry.operation, entry.address) for entry in narrowing)
        assert safety_verdict(narrowing, baseline, staged=baseline).changes == ()

    # `asil_capability`

    @pytest.mark.parametrize("element", ["CORE0", "RAM0"])
    def test_an_update_entering_a_capability_fires_on_a_core_and_on_a_memory(self, element: str) -> None:
        assert is_safety_relevant("update", terse_address(HARDWARE_LAYER, element, "asil_capability"))

    def test_raising_a_cores_capability_is_a_raise_capability(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        delta = _resource_update("CORE0", "asil_capability", "B", "D")
        (change,) = safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes
        assert change.kind is legacy_authorization.SafetyChangeKind.RAISE_CAPABILITY
        assert (change.resource, change.field, change.old, change.new) == ("CORE0", "asil_capability", "B", "D")

    def test_clearing_a_memorys_capability_below_d_is_a_raise_capability(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        """`B -> None` reaches the classifier as `{"asil_capability": None}`, key present: a clear.

        For the budget fields that `None` would mean "leave alone".
        """
        delta = _resource_update("RAM0", "asil_capability", "B", None)
        (change,) = safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes
        assert change.kind is legacy_authorization.SafetyChangeKind.RAISE_CAPABILITY
        assert (change.resource, change.old, change.new) == ("RAM0", "B", None)

    @pytest.mark.parametrize(
        ("baseline_level", "staged_level"),
        [(None, "A"), ("D", None), ("C", "A"), (None, "D"), ("B", "B")],
        ids=["declared-where-none-stood", "D-cleared", "lowered", "D-declared-where-none-stood", "rewritten"],
    )
    def test_the_moves_that_refuse_no_less_are_not_asked_about(
        self, baseline_level: str | None, staged_level: str | None
    ) -> None:
        hardware = (  # noqa: F811 - shadows the imported fixture
            Processor(name="CPU", kind="processor"),
            Core(name="CORE0", kind="core", threshold=0.7, enforcement="strict", asil_capability=baseline_level),
        )
        delta = _resource_update("CORE0", "asil_capability", baseline_level, staged_level)

        assert is_safety_relevant(delta[0].operation, delta[0].address), "firing is not a verdict"
        assert safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes == ()

    def test_creating_a_rated_core_is_not_asked_about(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        # A `create` of an element is not in the hardware predicate.
        delta = [
            delta_entry(
                "create",
                terse_address(HARDWARE_LAYER, "CORE9"),
                after={"name": "CORE9", "kind": "core", "threshold": 0.7, "asil_capability": "D"},
            )
        ]
        assert not is_safety_relevant(delta[0].operation, delta[0].address)
        assert safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes == ()

    def test_a_capability_on_the_processor_answers_an_empty_verdict(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        # An address carries no kind; the classifier reads it.
        delta = _resource_update("CPU", "asil_capability", None, "D")
        assert is_safety_relevant(delta[0].operation, delta[0].address)
        assert safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes == ()

    def test_a_capability_outside_the_five_levels_fails_closed(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        delta = _resource_update("CORE0", "asil_capability", "B", "E")
        with pytest.raises(legacy_authorization.SafetyClassificationError, match="asil_capability"):
            safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware))

    def test_a_threshold_and_a_capability_raised_on_one_core_are_one_question_with_two_changes(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
    ) -> None:
        delta = [
            *_resource_update("CORE0", "asil_capability", "B", "D"),
            *_resource_update("CORE0", "threshold", 0.7, 0.9),
        ]
        changes = safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes
        assert {change.resource for change in changes} == {"CORE0"}
        # The classifier's field order, the capability last, whatever the delta's order.
        assert [change.field for change in changes] == ["threshold", "asil_capability"]

    def test_the_deletion_prompt_names_a_rated_elements_capability_and_not_an_unrated_ones(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
    ) -> None:
        remove_core = [delta_entry("remove", terse_address(HARDWARE_LAYER, "CORE0"), before={"name": "CORE0"})]
        (rated,) = safety_verdict(remove_core, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes
        assert rated.old == "kind=core, threshold=0.7, enforcement=strict, asil_capability=B"

        unrated = (Core(name="CORE0", kind="core", threshold=0.7, enforcement="strict"),)
        (plain,) = safety_verdict(remove_core, baseline_snapshot(unrated), staged=baseline_snapshot(unrated)).changes
        assert plain.old == "kind=core, threshold=0.7, enforcement=strict"

    def test_a_clear_through_the_real_differ_is_asked_and_a_declaration_is_not(self, project: Path) -> None:  # noqa: F811 - the imported fixture
        """Over the real differ, a clear is an `update` to `None` and asked; a declaration is silent.

        The differ never emits a `remove` at the field.
        """

        def rate(level: str) -> Callable[[dict[str, Any]], None]:
            def edit(document: dict[str, Any]) -> None:
                document["asil_capability"] = level

            return edit

        def clear(document: dict[str, Any]) -> None:
            del document["asil_capability"]

        cleared, baseline = _ram0_delta(project, clear, prepare=rate("A"))
        assert [(entry.operation, entry.address, entry.before, entry.after) for entry in cleared] == [
            ("update", terse_address(HARDWARE_LAYER, "RAM0", "asil_capability"), "A", None)
        ]
        (change,) = safety_verdict(cleared, baseline, staged=baseline).changes
        assert (change.kind, change.old, change.new) == (
            legacy_authorization.SafetyChangeKind.RAISE_CAPABILITY,
            "A",
            None,
        )

        declared, baseline = _ram0_delta(project, rate("A"))
        assert [(entry.before, entry.after) for entry in declared] == [(None, "A")]
        assert safety_verdict(declared, baseline, staged=baseline).changes == ()


class TestTheAdmissionsDeltaShape:
    """What `editing/delta.py` really emits for a widened `accessible`, over two real snapshots.

    A hand-built entry could pin a verdict over a shape the projection never
    produces. Does **not** reach the applied result: the writer's bytes are
    `test_editing_apply.py`'s, the staged model's legality `check-model`'s.
    """

    def test_admitting_a_core_is_a_create_at_the_members_own_address(self, project: Path) -> None:  # noqa: F811 - the imported fixture
        delta, _baseline = _ram0_delta(project, _accessible("CORE0", "CORE1"))
        assert len(delta) == 1, f"expected one entry for one admitted core, got {[e.summary for e in delta]}"
        (entry,) = delta
        assert entry.operation == "create"
        assert entry.address == ACCESSIBLE_MEMBER
        assert entry.after == "CORE1"

    def test_the_guard_fires_on_that_entry(self, project: Path) -> None:  # noqa: F811 - the imported fixture
        delta, _baseline = _ram0_delta(project, _accessible("CORE0", "CORE1"))
        assert is_safety_relevant(delta[0].operation, delta[0].address)

    def test_a_reordering_is_an_update_at_the_field_and_is_not_a_safety_act(self, project: Path) -> None:  # noqa: F811 - the imported fixture
        """A reordering is one `update` at the collection's address and admits nobody: no weakening."""
        delta, baseline = _ram0_delta(
            project,
            _accessible("CORE1", "CORE0"),
            prepare=_accessible("CORE0", "CORE1"),
        )
        assert [entry.operation for entry in delta] == ["update"]
        assert delta[0].address == terse_address(HARDWARE_LAYER, "RAM0", "accessible")
        assert (delta[0].before, delta[0].after) == (["CORE0", "CORE1"], ["CORE1", "CORE0"])
        assert not is_safety_relevant(delta[0].operation, delta[0].address)
        assert safety_verdict(delta, baseline, staged=baseline).changes == ()

    def test_two_admitted_cores_are_one_question_about_one_memory(self, project: Path) -> None:  # noqa: F811 - the imported fixture
        """Two admissions fold into one verdict entry: the classifier is asked once per element."""
        # Declared before the baseline is taken, so the delta carries only the
        # two admissions.
        (project / "model" / "hardware" / "CORE2.yaml").write_text(
            yaml.safe_dump({"name": "CORE2", "kind": "core", "threshold": 0.7, "enforcement": "strict"}),
            encoding="utf-8",
            newline="\n",
        )
        delta, baseline = _ram0_delta(project, _accessible("CORE0", "CORE1", "CORE2"))
        assert [entry.operation for entry in delta] == ["create", "create"]
        (change,) = safety_verdict(delta, baseline, staged=baseline).changes
        assert change.kind is legacy_authorization.SafetyChangeKind.WIDEN_ACCESS
        assert change.new == ["CORE0", "CORE1", "CORE2"]
        assert "admits CORE1, CORE2" in change.describe()

    def test_an_admission_bundled_with_a_threshold_raise_is_two_weakenings_in_the_declared_order(
        self,
        project: Path,  # noqa: F811 - the imported fixture
    ) -> None:
        """The shipped vector's change set: two weakenings, in `_SAFETY_FIELD_ORDER`, not the delta's order."""

        def edit(document: dict[str, Any]) -> None:
            document["accessible"] = ["CORE0", "CORE1"]
            document["threshold"] = 0.9

        delta, baseline = _ram0_delta(project, edit)
        kinds = [change.kind for change in safety_verdict(delta, baseline, staged=baseline).changes]
        assert kinds == [
            legacy_authorization.SafetyChangeKind.RAISE_THRESHOLD,
            legacy_authorization.SafetyChangeKind.WIDEN_ACCESS,
        ]

    def test_the_hand_built_member_delta_is_the_one_the_projection_produces(self, project: Path) -> None:  # noqa: F811 - the imported fixture
        # Holds the parity table's `_member_change` to the projection.
        derived, _baseline = _ram0_delta(project, _accessible("CORE0", "CORE1"))
        built = _member_change("RAM0", "accessible", ["CORE0"], ["CORE0", "CORE1"])
        assert [(entry.operation, entry.address, entry.after) for entry in derived] == [
            (entry.operation, entry.address, entry.after) for entry in built
        ]


class TestTheSafetyVerdictOverAChangeSet:
    """What reading the delta gains over reading a call's arguments."""

    def test_a_change_set_with_no_hardware_edit_is_not_a_safety_act(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        empty = baseline_snapshot(hardware, swcs=[baseline_component("ExampleSWC")])
        verdict = safety_verdict([delta_entry("update", SWC_DESCRIPTION, before="a", after="b")], empty, staged=empty)
        assert not verdict.is_safety_act

    def test_a_weakening_bundled_with_unrelated_edits_is_still_classified(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        # Classified on its outcome, so a weakening cannot hide behind other operations.
        delta = [
            delta_entry("update", SWC_DESCRIPTION, before="a", after="b"),
            delta_entry("update", terse_address(HARDWARE_LAYER, "RAM0", "threshold"), before=0.8, after=0.95),
            delta_entry("create", terse_address("implementation_types", "uint16"), after={"name": "uint16"}),
        ]
        empty = baseline_snapshot(hardware, swcs=[baseline_component("ExampleSWC")])
        verdict = safety_verdict(delta, empty, staged=empty)
        assert [change.kind for change in verdict.changes] == [legacy_authorization.SafetyChangeKind.RAISE_THRESHOLD]
        assert verdict.changes[0].resource == "RAM0"

    def test_every_weakening_is_carried_not_the_first(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        # A verdict reporting the first match would under-describe what the user approves.
        delta = [
            delta_entry("update", terse_address(HARDWARE_LAYER, "RAM0", "threshold"), before=0.8, after=0.95),
            delta_entry("update", terse_address(HARDWARE_LAYER, "RAM0", "size"), before=262144, after=524288),
            delta_entry(
                "update", terse_address(HARDWARE_LAYER, "CORE0", "enforcement"), before="strict", after="advisory"
            ),
        ]
        kinds = [
            change.kind
            for change in safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes
        ]
        assert kinds == [
            legacy_authorization.SafetyChangeKind.RAISE_THRESHOLD,
            legacy_authorization.SafetyChangeKind.ENLARGE_POOL,
            legacy_authorization.SafetyChangeKind.WEAKEN_ENFORCEMENT,
        ]

    def test_old_and_new_are_the_delta_entrys_before_and_after(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        # `old` is read off the baseline resource, not off `before`; this pins
        # that the two are the same value.
        delta = _resource_update("RAM0", "threshold", 0.8, 0.95)
        change = safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes[0]
        assert (change.old, change.new) == (delta[0].before, delta[0].after)

    def test_removing_a_memory_renders_the_whole_of_it(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        delta = [delta_entry("remove", terse_address(HARDWARE_LAYER, "RAM0"), before={"name": "RAM0"})]
        change = safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes[0]
        assert change.kind is legacy_authorization.SafetyChangeKind.DELETE_RESOURCE
        assert "size=262144" in str(change.old) and change.new is None

    def test_an_element_the_baseline_does_not_hold_fails_closed(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        # A guard that cannot read the current values must not report "not weakening".
        delta = [delta_entry("remove", terse_address(HARDWARE_LAYER, "NoSuchPool"), before={"name": "NoSuchPool"})]
        with pytest.raises(legacy_authorization.SafetyClassificationError):
            safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware))

    def test_the_verdict_is_labelled_with_the_change_set(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        delta = _resource_update("RAM0", "threshold", 0.8, 0.95)
        assert safety_verdict(
            delta,
            baseline_snapshot(hardware),
            staged=baseline_snapshot(hardware),
            change_set_id="cs-20260816T102241Z-4f19c2",
        ).tool == ("cs-20260816T102241Z-4f19c2")

    def test_one_element_touched_twice_is_one_question(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        # Grouping is per element: one question about RAM0, one line per weakening.
        delta = [
            delta_entry("update", terse_address(HARDWARE_LAYER, "RAM0", "size"), before=262144, after=524288),
            delta_entry("update", terse_address(HARDWARE_LAYER, "RAM0", "threshold"), before=0.8, after=0.95),
        ]
        changes = safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes
        assert {change.resource for change in changes} == {"RAM0"}
        # The classifier's own field order, not the delta's.
        assert [change.field for change in changes] == ["threshold", "size"]

    def test_a_one_shot_iterator_of_hardware_is_read_as_often_as_the_verdict_needs(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
    ) -> None:
        """The annotation admits a generator, so the verdict reads the baseline as often as it needs.

        An exhausted iterator raised a `SafetyClassificationError` indistinguishable
        from a real one. The delta exercises both readers.
        """
        delta = [
            *_member_change("RAM0", "accessible", ["CORE0"], ["CORE0", "CORE1"]),
            delta_entry(
                "update", terse_address(HARDWARE_LAYER, "CORE0", "enforcement"), before="strict", after="advisory"
            ),
        ]
        expected = [
            (change.kind, change.resource, change.new)
            for change in safety_verdict(delta, baseline_snapshot(hardware), staged=baseline_snapshot(hardware)).changes
        ]

        from_iterator = safety_verdict(delta, baseline_snapshot(iter(hardware)), staged=baseline_snapshot(hardware))

        assert [(change.kind, change.resource, change.new) for change in from_iterator.changes] == expected
        assert len(expected) == 2

    def test_a_one_shot_iterator_of_staged_hardware_is_read_as_often_as_the_verdict_needs(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
    ) -> None:
        """The staged model's ``hardware`` is materialized once too, as the baseline's is.

        A partition entry reads the staged layer more than once; an exhausted
        iterator read the lowered level as withdrawn.
        """
        from swcraft_tools.schema import Partition

        before = (*hardware, Partition(kind="partition", name="P_Rated", core="CORE0", asil="D"))
        after = (*hardware, Partition(kind="partition", name="P_Rated", core="CORE0", asil="B"))
        delta = [delta_entry("update", terse_address(HARDWARE_LAYER, "P_Rated", "asil"), before="D", after="B")]
        expected = [
            (change.kind, change.resource, change.new)
            for change in safety_verdict(delta, baseline_snapshot(before), staged=baseline_snapshot(after)).changes
        ]

        from_iterator = safety_verdict(delta, baseline_snapshot(before), staged=baseline_snapshot(iter(after)))

        assert [(change.kind, change.resource, change.new) for change in from_iterator.changes] == expected
        assert expected == [(legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION, "P_Rated", "B")]
