"""What the authorization gate mints, and the four ways a weakening is cancelled."""

from __future__ import annotations

import ast
import dataclasses
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from editing_authorization_support import (
    AUTHORIZATION_FAMILY,
    CLEAN_PROJECT,
    EXAMPLES_BASIC_MODEL,
    MEMBER_SITES,
    PARTITION_ARGUED_TEXT,
    RENAME_TWIN_BODY,
    SPEED_LINK,
    baseline_snapshot,
    clean_project,
    combined_edits,
    committed_with,
    committed_with_notes,
    crosswise_rename_pairs,
    delta_entry,
    delta_over,
    drop_component,
    edit_requirement,
    findings_after,
    fixture_verdict_rows,
    hardware,  # noqa: F401 - the fixture, found by name
    join_task,
    moved_to,
    outcome_delta,
    prepared_rules,
    read_yaml,
    remove_component,
    remove_file,
    rename_component,
    renames_of,
    safety_fixture_delta,
    safety_rules,
    satisfies_at,
    terse_address,
    twin_rename_pairs,
    write_component,
    write_yaml,
)
from engine_model import assign_uuids
from golden_models import SAFETY_MODEL_ROOT
from model_files import write_model_element
from swcraft_tools import authorization as legacy_authorization
from swcraft_tools.editing import safety_guard
from swcraft_tools.editing.authorization import ApprovalDecision
from swcraft_tools.editing.safety_guard import safety_verdict
from swcraft_tools.schema import (
    Hardware,
    Partition,
)
from swcraft_tools.validator import check_cross_layer_consistency

# The gate mints, and it asks per candidate


def _rate_element(interface: str, element: str, level: str) -> Callable[[Path], None]:
    """Give one data element a level it did not carry."""

    def edit(root: Path) -> None:
        document = read_yaml(root / "interfaces" / f"{interface}.yaml")
        for member in document["data_elements"]:
            if member["name"] == element:
                member["asil"] = level
        write_yaml(root / "interfaces" / f"{interface}.yaml", document)

    return edit


def _drop_measure(component: str, port: str, key: str) -> Callable[[Path], None]:
    """Take one key out of one port's ``measures`` map."""

    def edit(root: Path) -> None:
        path = root / "swc" / "safety" / f"{component}.yaml"
        document = read_yaml(path)
        for member in document["ports"]:
            if member["name"] == port:
                member["measures"].pop(key, None)
                if not member["measures"]:
                    del member["measures"]
        write_yaml(path, document)

    return edit


def _remove_port(component: str, port: str) -> Callable[[Path], None]:
    """Take one whole port off one component."""

    def edit(root: Path) -> None:
        path = root / "swc" / "safety" / f"{component}.yaml"
        document = read_yaml(path)
        document["ports"] = [member for member in document["ports"] if member["name"] != port]
        write_yaml(path, document)

    return edit


def _repoint_port(component: str, port: str, **fields: Any) -> Callable[[Path], None]:
    """Write one port's own fields — its ``direction``, its ``interface`` — and drop its map."""

    def edit(root: Path) -> None:
        path = root / "swc" / "safety" / f"{component}.yaml"
        document = read_yaml(path)
        for member in document["ports"]:
            if member["name"] == port:
                member.update(fields)
                member.pop("measures", None)
        write_yaml(path, document)

    return edit


def _leave_task(task: str, component: str, runnable: str) -> Callable[[Path], None]:
    """Take one runnable out of one task's schedule."""

    def edit(root: Path) -> None:
        path = root / "tasks" / f"{task}.yaml"
        document = read_yaml(path)
        document["runnables"] = [
            reference
            for reference in document["runnables"]
            if (reference["swc"], reference["runnable"]) != (component, runnable)
        ]
        write_yaml(path, document)

    return edit


def _second_runnable(component: str, runnable: str) -> Callable[[Path], None]:
    """Give one component one more runnable, scheduled nowhere, which mints nothing."""

    def edit(root: Path) -> None:
        path = root / "swc" / "safety" / f"{component}.yaml"
        document = read_yaml(path)
        document["runnables"].append({"name": runnable, "events": [{"type": "timing", "period": 0.2}]})
        write_yaml(path, document)

    return edit


#: The two readable measures ``TorqueLimiter`` carries in the committed fixture,
#: spelled once for the cases that assert them re-declared under a new name.
_DEBUG_MEASURE = "Watchdog on the debug channel — a measure declared ahead of need."
_STATUS_MEASURE = "End-to-end protection profile 4 on the status signal."

#: The argument ``Task_Argued`` carries in the committed fixture. Free prose
#: names no level pair, so the text does not record its members' levels.
_ARGUED_TEXT = (
    "The two components run in separate memory partitions with timing protection; "
    "the argument is recorded in the item's safety case."
)


class TestTheDiscriminatorMintsWhatNoAddressArmProduces:
    """An outcome may mint a candidate no address arm produces: a standing argument going live.

    Without it such a change set committed with an empty verdict. The two
    families are not one rule: a ``measures`` map is compared as the set of
    keys it answers for, so answering one more element asks; a task has no
    level of its own, so a mix moving under a live ``coexistence`` asks nothing.
    """

    def test_rating_an_element_under_a_standing_measure_asks(self, tmp_path: Path) -> None:
        """Rating ``debug``, which ``TorqueLimiter.rPlain`` already measures, asks.

        The one entry, a raised data-element level, is no weakening itself and
        no address arm produces a candidate.
        """
        assert fixture_verdict_rows(tmp_path, _rate_element("IPlainSignals", "debug", "A")) == (
            (
                "declare_measure",
                "TorqueLimiter.rPlain",
                "measures",
                None,
                {"debug": "Watchdog on the debug channel — a measure declared ahead of need."},
            ),
        )

    def test_the_control_shows_the_standing_measure_is_what_answers_it(self, tmp_path: Path) -> None:
        """Without the map the same rating mints the finding, so the map really answers one."""
        with_map = findings_after(tmp_path / "with", _rate_element("IPlainSignals", "debug", "A"))
        without = findings_after(
            tmp_path / "without",
            combined_edits(
                _rate_element("IPlainSignals", "debug", "A"), _drop_measure("TorqueLimiter", "rPlain", "debug")
            ),
        )

        closed = Counter(without) - Counter(with_map)
        assert dict(closed) == {"safety.consumer-above-element": 1}, (with_map, without)

    def test_a_QM_component_joining_an_ARGUED_task_asks(self, tmp_path: Path) -> None:
        """A ``QM`` component joining ``Task_Homogeneous`` makes it mixed, and the standing text goes live.

        The argument going live and the argument declared are the family's two
        questions; a task mixed on both sides has not changed.
        """
        assert fixture_verdict_rows(tmp_path, join_task("Task_Homogeneous", "DiagnosticsAgent", "Diagnose")) == (
            (
                "declare_coexistence",
                "Task_Homogeneous",
                "coexistence",
                "",
                "Written ahead of a re-rating; nothing reads it while the task is homogeneous.",
            ),
        )

    def test_the_control_shows_the_standing_text_is_what_answers_it(self, tmp_path: Path) -> None:
        """Without the text the same movement mints ``safety.task-mixed-asil``."""

        def without_the_text(root: Path) -> None:
            join_task("Task_Homogeneous", "DiagnosticsAgent", "Diagnose")(root)
            document = read_yaml(root / "tasks" / "Task_Homogeneous.yaml")
            del document["coexistence"]
            write_yaml(root / "tasks" / "Task_Homogeneous.yaml", document)

        with_text = findings_after(tmp_path / "with", join_task("Task_Homogeneous", "DiagnosticsAgent", "Diagnose"))
        without = findings_after(tmp_path / "without", without_the_text)

        closed = Counter(without) - Counter(with_text)
        assert dict(closed) == {"safety.task-mixed-asil": 1}, (with_text, without)

    def test_a_level_ADDED_to_an_already_argued_mix_asks_NOTHING(self, tmp_path: Path) -> None:
        """A level added to an already argued mix asks nothing.

        ``safety.task-mixed-asil`` judges only whether the task is mixed and
        argued; the model does not record which levels an argument was written
        about, so the reviewer could not be shown the change.
        """
        rows = fixture_verdict_rows(
            tmp_path,
            join_task("Task_Argued", "DiagnosticsAgent", "DiagnoseSlow"),
            prepare=_second_runnable("DiagnosticsAgent", "DiagnoseSlow"),
        )

        assert rows == ()

    def test_the_argued_PAIR_REPLACED_asks_NOTHING_EITHER(self, tmp_path: Path) -> None:
        """The argued task's B member replaced by a ``QM`` one asks nothing.

        The text names no level pair, so the task is mixed and argued before
        and after, which is all rule 5 can see.
        """
        rows = fixture_verdict_rows(
            tmp_path,
            combined_edits(
                join_task("Task_Argued", "DiagnosticsAgent", "DiagnoseSlow"),
                _leave_task("Task_Argued", "SpeedSensor", "SampleSpeed"),
            ),
            prepare=_second_runnable("DiagnosticsAgent", "DiagnoseSlow"),
        )

        assert rows == ()

    def test_a_members_level_RAISED_inside_an_argued_mix_asks_NOTHING(self, tmp_path: Path) -> None:
        """Raising ``SpeedSensor``'s level inside ``Task_Argued`` asks nothing.

        A task has no level of its own. Lowering a member does ask, at the
        component's own owner (the neighbouring class).
        """
        assert fixture_verdict_rows(tmp_path, _declare_component_level("SpeedSensor", "C")) == ()

    def test_a_member_that_adds_no_LEVEL_to_the_mix_asks_nothing(self, tmp_path: Path) -> None:
        """``PlainWorker`` (B, which the mix spans) joining ``Task_Argued`` asks nothing.

        The four member movements are enumerated so a change names which one asks.
        """
        assert fixture_verdict_rows(tmp_path, join_task("Task_Argued", "PlainWorker", "WorkSlow")) == ()

    def test_a_declaration_an_address_arm_DOES_attribute_is_asked_once(self, tmp_path: Path) -> None:
        """A new measure the shape arm attributes is asked once: the mint is a remainder."""

        def declare(root: Path) -> None:
            path = root / "swc" / "safety" / "PlainWorker.yaml"
            document = read_yaml(path)
            for member in document["ports"]:
                if member["name"] == "rPlain":
                    member["measures"] = {"status": "A newly written end-to-end profile."}
            write_yaml(path, document)

        assert fixture_verdict_rows(tmp_path, declare) == (
            (
                "declare_measure",
                "PlainWorker.rPlain[status]",
                "measures",
                None,
                "A newly written end-to-end profile.",
            ),
        )


class TestBundlingCanNeitherCancelAQuestionNorInventOne:
    """The comparison is per candidate, so bundling neither cancels nor invents a question.

    Model-wide counters would let an unrelated removal or raise cancel a real
    question, and a nil rename invent one. Each bundle must say what its two
    movements say apart.
    """

    def test_an_unrelated_withdrawal_does_not_cancel_a_mint(self, tmp_path: Path) -> None:
        rated = _rate_element("IPlainSignals", "debug", "A")
        withdrawn = _remove_port("PlainWorker", "rPlainBlank")

        alone = fixture_verdict_rows(tmp_path / "alone", rated)
        other = fixture_verdict_rows(tmp_path / "other", withdrawn)
        bundled = fixture_verdict_rows(tmp_path / "bundled", combined_edits(rated, withdrawn))

        assert alone == (
            (
                "declare_measure",
                "TorqueLimiter.rPlain",
                "measures",
                None,
                {"debug": "Watchdog on the debug channel — a measure declared ahead of need."},
            ),
        )
        assert other == (("lower_allocation", "PlainWorker.rPlainBlank", "measures", ["status"], None),)
        assert sorted(bundled) == sorted(alone + other)

    def test_an_unrelated_rating_does_not_cancel_a_withdrawal(self, tmp_path: Path) -> None:
        """An unclassified level raise beside a withdrawal does not silence the withdrawal."""
        withdrawn = _remove_port("TorqueLimiter", "rPlainMeasured")
        raised = _rate_element("ISafetySignals", "raw", "D")

        alone = fixture_verdict_rows(tmp_path / "alone", withdrawn)
        bundled = fixture_verdict_rows(tmp_path / "bundled", combined_edits(withdrawn, raised))

        assert alone == (("lower_allocation", "TorqueLimiter.rPlainMeasured", "measures", ["status"], None),)
        assert bundled == alone

    def test_a_nil_rename_bundled_with_a_real_withdrawal_invents_no_line(self, tmp_path: Path) -> None:
        """A nil rename of ``PlainWorker`` beside a real withdrawal: only the departed port is named."""
        renamed = rename_component("PlainWorker", "PW2")
        withdrawn = _remove_port("TorqueLimiter", "rPlainMeasured")

        assert fixture_verdict_rows(tmp_path / "rename", renamed) == ()
        assert fixture_verdict_rows(tmp_path / "bundled", combined_edits(renamed, withdrawn)) == (
            ("lower_allocation", "TorqueLimiter.rPlainMeasured", "measures", ["status"], None),
        )

    def test_a_rename_bundled_with_a_new_declaration_asks_once(self, tmp_path: Path) -> None:
        """A renamed port re-declares the map it already had; only the new one is a declaration."""

        def declare(root: Path) -> None:
            path = root / "swc" / "safety" / "PlainWorker.yaml"
            document = read_yaml(path)
            for member in document["ports"]:
                if member["name"] == "rPlain":
                    member["measures"] = {"status": "A newly written end-to-end profile."}
            write_yaml(path, document)

        renamed = rename_component("TorqueLimiter", "TL2")

        assert fixture_verdict_rows(tmp_path / "rename", renamed) == ()
        assert fixture_verdict_rows(tmp_path / "bundled", combined_edits(renamed, declare)) == (
            ("declare_measure", "PlainWorker.rPlain[status]", "measures", None, "A newly written end-to-end profile."),
        )


class TestABearerRemovedWholeIsAnACTAndNotACounter:
    """A bearer removed whole asks, answered from the removed element, not from finding counts.

    The model is asked only whether an element carrying the same thing is still
    there, which tells a withdrawal from a rename.
    """

    @staticmethod
    def _with_a_plain_bearer(root: Path) -> None:
        """A component that declares ASIL D, carries no port and answers no rule."""
        write_component(
            root,
            {
                "name": "Auxiliary",
                "type": "application",
                "description": "Declares ASIL D and consumes nothing, so it contributes no finding.",
                "asil": "D",
                "runnables": [{"name": "AuxWork", "events": [{"type": "timing", "period": 0.02}]}],
                "handle_termination_and_restart": "no_support",
                "satisfies": ["REQ-SAFETY-001@1"],
            },
        )
        composition = read_yaml(root / "compositions" / "Root.yaml")
        composition["members"].append({"name": "Auxiliary", "type": "Auxiliary"})
        write_yaml(root / "compositions" / "Root.yaml", composition)

    def test_a_bearer_that_moves_no_finding_still_asks(self, tmp_path: Path) -> None:
        delta, baseline, staged = outcome_delta(
            tmp_path,
            SAFETY_MODEL_ROOT,
            remove_component("Auxiliary"),
            prepare=self._with_a_plain_bearer,
        )
        before = prepared_rules(tmp_path / "before", self._with_a_plain_bearer)
        after = safety_rules(tmp_path / "model")

        assert sorted(before) == sorted(after), "the removal must move no finding, or this case proves nothing"
        assert [
            (change.resource, change.field, change.old)
            for change in safety_verdict(delta, baseline, staged=staged).changes
        ] == [("Auxiliary", "asil", "D")]

    def test_lowering_a_components_own_level_asks_although_it_is_renamed_in_the_same_change_set(
        self, tmp_path: Path
    ) -> None:
        """A level lowered in place and lowered under a rename both ask.

        Decided by whether an element carrying ASIL D is still there.
        """

        def rename_and_lower(root: Path) -> None:
            rename_component("TorqueLimiter", "TL2")(root)
            document = read_yaml(root / "swc" / "safety" / "TL2.yaml")
            document["asil"] = "QM"
            write_yaml(root / "swc" / "safety" / "TL2.yaml", document)

        # One line, the component's: the mix of `Task_Argued` moves under a
        # live argument, which asks nothing.
        in_place = fixture_verdict_rows(tmp_path / "in-place", _declare_component_level("TorqueLimiter", "QM"))
        assert in_place == (("lower_allocation", "TorqueLimiter", "asil", "D", "QM"),)
        # A rename bundled with an edit is a removal and a creation, so every
        # owner the removal empties asks (the fail-safe direction): the level,
        # both readable maps, and `TL2`'s two declarations.
        assert fixture_verdict_rows(tmp_path / "renamed", rename_and_lower) == (
            ("lower_allocation", "TorqueLimiter", "asil", "D", None),
            ("lower_allocation", "TorqueLimiter.rPlain", "measures", ["debug"], None),
            ("lower_allocation", "TorqueLimiter.rPlainMeasured", "measures", ["status"], None),
            ("declare_measure", "TL2.rPlain", "measures", None, {"debug": _DEBUG_MEASURE}),
            ("declare_measure", "TL2.rPlainMeasured", "measures", None, {"status": _STATUS_MEASURE}),
        )


def _declare_component_level(component: str, level: str) -> Callable[[Path], None]:
    """Write one component's own ``asil``, in either direction."""

    def edit(root: Path) -> None:
        path = root / "swc" / "safety" / f"{component}.yaml"
        document = read_yaml(path)
        document["asil"] = level
        write_yaml(path, document)

    return edit


class TestTheThreeAddressesOfOneWithdrawalAgree:
    """A measured ``require`` port stops being one: three addresses, one answer.

    Removing, flipping to ``provide`` and re-pointing all withdraw what the
    removal withdraws, compared on what a rule reads off the port both ways.
    """

    EXPECTED = (("lower_allocation", "TorqueLimiter.rPlainMeasured", "measures", ["status"], None),)

    def test_removing_the_port(self, tmp_path: Path) -> None:
        assert fixture_verdict_rows(tmp_path, _remove_port("TorqueLimiter", "rPlainMeasured")) == self.EXPECTED

    def test_flipping_it_to_provide(self, tmp_path: Path) -> None:
        assert (
            fixture_verdict_rows(tmp_path, _repoint_port("TorqueLimiter", "rPlainMeasured", direction="provide"))
            == self.EXPECTED
        )

    def test_re_pointing_it_at_an_interface_that_declares_nothing(self, tmp_path: Path) -> None:
        assert (
            fixture_verdict_rows(tmp_path, _repoint_port("TorqueLimiter", "rPlainMeasured", interface="IDiagnostics"))
            == self.EXPECTED
        )


class TestAnUnlinkAsksWhateverTheComponentDECLARES:
    """An unlink asks even where the component declares its own level at or above the withdrawn one.

    The allocation is an act, not re-decided against a finding set.
    """

    def test_unlinking_a_component_that_declares_the_same_level_asks(self, tmp_path: Path) -> None:
        def unlink(root: Path) -> None:
            worker = root / "swc" / "safety" / "PlainWorker.yaml"
            held = read_yaml(worker)
            held["satisfies"] = [link for link in held["satisfies"] if link != "REQ-SAFETY-002@1"]
            write_yaml(worker, held)

        assert fixture_verdict_rows(tmp_path, unlink) == (
            ("lower_allocation", "PlainWorker", "satisfies", "REQ-SAFETY-002@1", None),
        )

    def test_a_component_the_staged_model_no_longer_holds_withdraws_nothing_through_its_links(
        self, tmp_path: Path
    ) -> None:
        """An allocation to a component gone from the staged model protects nothing.

        A deleted component is asked about as the component, not per requirement.
        """
        assert fixture_verdict_rows(tmp_path / "renamed", rename_component("SpeedSensor", "SS2")) == ()
        assert [row[1] for row in fixture_verdict_rows(tmp_path / "deleted", remove_component("TorqueLimiter"))] == [
            "TorqueLimiter",
            "TorqueLimiter.rPlain",
            "TorqueLimiter.rPlainMeasured",
        ]


class TestAPortsAndARunnablesUnlinkAskLikeTheComponents:
    """A link on a component, a port or a runnable asks the same question.

    :func:`~swcraft_tools.trace.component_requirement_ids` reads all three sites;
    only the resource differs, naming the list that lost the link.
    """

    @pytest.mark.parametrize("site", MEMBER_SITES, ids=["a-port", "a-runnable"])
    def test_the_member_sites_unlink_asks_where_the_maximum_drops(self, tmp_path: Path, site: tuple[str, str]) -> None:
        """``SpeedSensor`` derives ``B`` from the one link, so removing it drops the maximum to ``QM``."""
        resource = f"SpeedSensor.{site[0]}[{site[1]}]"
        delta, baseline, staged = outcome_delta(
            tmp_path,
            SAFETY_MODEL_ROOT,
            satisfies_at("SpeedSensor", site, lambda held: [link for link in held if link != SPEED_LINK]),
            prepare=moved_to(site),
        )

        (change,) = safety_verdict(delta, baseline, staged=staged).changes

        assert (change.kind, change.resource, change.field, change.old, change.new) == (
            legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION,
            resource,
            "satisfies",
            SPEED_LINK,
            None,
        )
        assert change.describe().startswith(f"'{resource}': satisfies {SPEED_LINK} -> none — ")

    @pytest.mark.parametrize("site", MEMBER_SITES, ids=["a-port", "a-runnable"])
    def test_the_member_sites_unlink_asks_nothing_where_another_requirement_keeps_the_level(
        self, tmp_path: Path, site: tuple[str, str]
    ) -> None:
        """The negative half: a second requirement at ``B`` on the component's own list keeps the maximum."""

        def second_requirement(root: Path) -> None:
            write_yaml(
                root / "requirements" / "REQ-SAFETY-004.yaml",
                {
                    "id": "REQ-SAFETY-004",
                    "title": "Speed plausibility",
                    "description": "Allocates ASIL B to the speed sensor a second time.",
                    "req_type": "req",
                    "version": 1,
                    "source": "architecture",
                    "asil": "B",
                },
            )
            satisfies_at("SpeedSensor", None, lambda held: [*held, "REQ-SAFETY-004@1"])(root)

        assert (
            fixture_verdict_rows(
                tmp_path,
                satisfies_at("SpeedSensor", site, lambda held: [link for link in held if link != SPEED_LINK]),
                prepare=combined_edits(moved_to(site), second_requirement),
            )
            == ()
        )

    @pytest.mark.parametrize("site", MEMBER_SITES, ids=["a-port", "a-runnable"])
    def test_removing_the_whole_member_that_carries_the_only_link_asks(
        self, tmp_path: Path, site: tuple[str, str]
    ) -> None:
        """The port or the runnable itself removed, its link with it: the maximum drops as for the member alone."""

        def drop_the_member(root: Path) -> None:
            path = root / "swc" / "safety" / "SpeedSensor.yaml"
            held = read_yaml(path)
            held[site[0]] = [member for member in held[site[0]] if member["name"] != site[1]]
            if not held[site[0]]:
                del held[site[0]]
            write_yaml(path, held)

        verdict = fixture_verdict_rows(tmp_path, drop_the_member, prepare=moved_to(site))

        assert [
            (kind, field, old, new)
            for kind, resource, field, old, new in verdict
            if resource.startswith("SpeedSensor")
            and kind == legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION.value
        ] == [(legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION.value, "asil", "B", "QM")], verdict


#: One element of each linkable layer that allocates nothing, with its file.
_NON_COMPONENT_BEARERS = [
    "tasks/Task_Homogeneous.yaml",
    "compositions/Root.yaml",
    "interfaces/ISafetySignals.yaml",
    "hardware/CORE0.yaml",
]


@pytest.mark.parametrize("relative", _NON_COMPONENT_BEARERS, ids=["task", "composition", "interface", "hardware"])
def test_removing_a_link_from_an_element_that_allocates_nothing_asks_nothing(tmp_path: Path, relative: str) -> None:
    """A link removed from a non-component element asks nothing: only components allocate a level."""

    def set_links(links: list[str]) -> Callable[[Path], None]:
        def apply(root: Path) -> None:
            document = read_yaml(root / relative)
            if links:
                document["satisfies"] = links
            else:
                document.pop("satisfies", None)
            write_yaml(root / relative, document)

        return apply

    assert fixture_verdict_rows(tmp_path, set_links([]), prepare=set_links([SPEED_LINK])) == ()


class TestAMovementThatWithdrawsNoAllocationAsksNothing:
    """``satisfies`` movements that leave the allocated maximum unchanged ask nothing."""

    def test_a_confirmation_edit_asks_nothing(self, tmp_path: Path) -> None:
        """``@1`` -> ``@2`` on each bearer, with the requirement's ``version``: the allocation is unchanged."""
        bump = combined_edits(
            edit_requirement("REQ-SAFETY-002", version=2),
            *(
                satisfies_at(
                    bearer, None, lambda held: ["REQ-SAFETY-002@2" if link == SPEED_LINK else link for link in held]
                )
                for bearer in ("SpeedSensor", "PlainWorker")
            ),
        )
        delta, baseline, staged = outcome_delta(tmp_path, SAFETY_MODEL_ROOT, bump)

        assert {(entry.operation, str(entry.address.element)) for entry in delta if entry.address.layer == "swc"} == {
            ("remove", "SpeedSensor"),
            ("create", "SpeedSensor"),
            ("remove", "PlainWorker"),
            ("create", "PlainWorker"),
        }, "the confirmation must reach the guard as the unlink-shaped remove it is"
        assert safety_verdict(delta, baseline, staged=staged).changes == ()

    def test_a_renamed_requirement_with_every_bearers_member_moved_asks_nothing(self, tmp_path: Path) -> None:
        """A renamed requirement with every bearer's member moved: the staged allocation still holds ``B``."""

        def rename(root: Path) -> None:
            held = read_yaml(root / "requirements" / "REQ-SAFETY-002.yaml")
            held["id"] = "REQ-SAFETY-020"
            write_yaml(root / "requirements" / "REQ-SAFETY-020.yaml", held)
            (root / "requirements" / "REQ-SAFETY-002.yaml").unlink()
            for bearer in ("SpeedSensor", "PlainWorker"):
                satisfies_at(
                    bearer, None, lambda links: ["REQ-SAFETY-020@1" if link == SPEED_LINK else link for link in links]
                )(root)

        delta, baseline, staged = outcome_delta(tmp_path, SAFETY_MODEL_ROOT, rename)

        assert ("element", "requirements", "REQ-SAFETY-020") in renames_of(delta)
        assert safety_verdict(delta, baseline, staged=staged).changes == ()

    def test_the_same_id_left_on_another_site_of_the_component_asks_nothing(self, tmp_path: Path) -> None:
        """The id kept on a port: the remaining level is the staged allocation, not the baseline minus the id."""
        assert (
            fixture_verdict_rows(
                tmp_path,
                satisfies_at("SpeedSensor", None, lambda held: [link for link in held if link != SPEED_LINK]),
                prepare=satisfies_at("SpeedSensor", ("ports", "pSafety"), lambda held: [*held, SPEED_LINK]),
            )
            == ()
        )

    @pytest.mark.parametrize(
        ("edit", "prepare"),
        [
            (edit_requirement("REQ-SAFETY-002", version=2), None),
            (edit_requirement("REQ-SAFETY-002", source="external"), None),
            (edit_requirement("REQ-SAFETY-002", derived_from=["REQ-SAFETY-001@1"]), None),
            (
                edit_requirement("REQ-SAFETY-002", derived_from=None),
                edit_requirement("REQ-SAFETY-002", derived_from=["REQ-SAFETY-001@1"]),
            ),
        ],
        ids=["version", "source", "derived-from-added", "derived-from-withdrawn"],
    )
    def test_a_derived_from_version_or_source_edit_asks_nothing(
        self, tmp_path: Path, edit: Callable[[Path], None], prepare: Callable[[Path], None] | None
    ) -> None:
        """No ``derived_from``, ``version`` or ``source`` edit is a safety act: only the ASIL allocation is."""
        delta, baseline, staged = outcome_delta(tmp_path, SAFETY_MODEL_ROOT, edit, prepare=prepare)

        assert delta, "the edit must actually produce a delta, or the silence proves nothing"
        assert safety_verdict(delta, baseline, staged=staged).changes == ()


#: Every element of the committed safety fixture, removed whole one at a time,
#: with the verdict written out by hand. Three rows worth naming:
#:
#: * ``interfaces/IPlainSignals.yaml`` withdraws the rated element and the three
#:   measure maps readable through it — lines no delta entry addresses, so
#:   :func:`_decide`'s own;
#: * ``swc/safety/DiagnosticsAgent.yaml`` is silent: it derives ``QM`` and both
#:   its maps are unreadable;
#: * ``tasks/Task_Mixed.yaml`` is silent although its deletion silences a
#:   ``safety.task-mixed-asil`` finding: it carried no argument (the limit in
#:   ``_withdrawn_by_removing_task``).
FIXTURE_REMOVALS: dict[str, list[tuple[str, str, str, Any, Any]]] = {
    "compositions/Root.yaml": [],
    "data_types/implementation/uint8.yaml": [],
    "data_types/base/uint8_base.yaml": [],
    "hardware/CPU.yaml": [],
    # Both rated `B`; a rated element's removal renders its capability after the budget.
    "hardware/CORE0.yaml": [
        ("delete_resource", "CORE0", "", "kind=core, threshold=0.7, enforcement=strict, asil_capability=B", None)
    ],
    "hardware/RAM0.yaml": [
        (
            "delete_resource",
            "RAM0",
            "",
            "kind=memory, size=4096, threshold=0.5, enforcement=strict, asil_capability=B",
            None,
        )
    ],
    # One partition per task, each rated `D`. The hardware fold decides only a
    # `Core` or a `Memory`; the comparison asks a partition's level withdrawn,
    # and its argument where it really was mixed (`P_Argued`: D and derived B).
    "hardware/P_Argued.yaml": [
        ("lower_allocation", "P_Argued", "asil", "D", None),
        ("lower_allocation", "P_Argued", "coexistence", PARTITION_ARGUED_TEXT, None),
    ],
    "hardware/P_Homogeneous.yaml": [("lower_allocation", "P_Homogeneous", "asil", "D", None)],
    "hardware/P_Mixed.yaml": [("lower_allocation", "P_Mixed", "asil", "D", None)],
    "interfaces/IDiagnostics.yaml": [],
    "interfaces/IPlainSignals.yaml": [
        ("lower_allocation", "IPlainSignals.status", "asil", "A", None),
        ("lower_allocation", "PlainWorker.rPlainBlank", "measures", ["status"], None),
        ("lower_allocation", "TorqueLimiter.rPlain", "measures", ["debug"], None),
        ("lower_allocation", "TorqueLimiter.rPlainMeasured", "measures", ["status"], None),
    ],
    "interfaces/ISafetySignals.yaml": [
        ("lower_allocation", "ISafetySignals.torque", "asil", "D", None),
        ("lower_allocation", "ISafetySignals.speed", "asil", "B", None),
    ],
    "requirements/REQ-SAFETY-001.yaml": [("lower_allocation", "REQ-SAFETY-001", "asil", "D", None)],
    # One line: `SpeedSensor` drops from B to QM. The task mix it moves adds
    # nothing: a task has no level of its own.
    "requirements/REQ-SAFETY-002.yaml": [("lower_allocation", "REQ-SAFETY-002", "asil", "B", None)],
    "requirements/REQ-SAFETY-003.yaml": [],
    "swc/safety/DiagnosticsAgent.yaml": [],
    "swc/safety/PlainWorker.yaml": [
        ("lower_allocation", "PlainWorker", "asil", "B", None),
        ("lower_allocation", "PlainWorker.rPlainBlank", "measures", ["status"], None),
    ],
    "swc/safety/SpeedSensor.yaml": [("lower_allocation", "SpeedSensor", "asil", "B", None)],
    "swc/safety/TorqueLimiter.yaml": [
        ("lower_allocation", "TorqueLimiter", "asil", "D", None),
        ("lower_allocation", "TorqueLimiter.rPlain", "measures", ["debug"], None),
        ("lower_allocation", "TorqueLimiter.rPlainMeasured", "measures", ["status"], None),
    ],
    "tasks/Task_Argued.yaml": [("lower_allocation", "Task_Argued", "coexistence", _ARGUED_TEXT, None)],
    "tasks/Task_Homogeneous.yaml": [],
    "tasks/Task_Mixed.yaml": [],
}


class TestEveryElementRemovedWholeIsAskedAboutWhatItCarried:
    """The broad replay: every element of both fixtures, removed one at a time.

    The expectations in :data:`FIXTURE_REMOVALS` are written by hand: an
    independent oracle, as a derived table would not be.
    """

    @pytest.mark.parametrize("relative", sorted(FIXTURE_REMOVALS), ids=lambda name: name)
    def test_the_safety_fixture(self, tmp_path: Path, relative: str) -> None:
        assert fixture_verdict_rows(tmp_path, remove_file(relative)) == tuple(
            tuple(row) for row in FIXTURE_REMOVALS[relative]
        )

    def test_the_fixture_table_names_every_element_of_the_fixture(self) -> None:
        """A file added to the fixture and not to the table fails here, by name."""
        held = {path.relative_to(SAFETY_MODEL_ROOT).as_posix() for path in SAFETY_MODEL_ROOT.rglob("*.yaml")}

        assert held == set(FIXTURE_REMOVALS)

    def test_a_project_that_has_not_adopted_ASIL_is_asked_NOTHING_about_any_element(self, tmp_path: Path) -> None:
        """``examples/basic``: every non-hardware removal is silent, one file at a time.

        ``hardware`` is excluded: its budgeted elements carry a check, and their
        deletion is ``DELETE_RESOURCE``.
        """
        for path in sorted(EXAMPLES_BASIC_MODEL.rglob("*.yaml"), key=lambda one: one.as_posix()):
            relative = path.relative_to(EXAMPLES_BASIC_MODEL).as_posix()
            if relative.startswith("hardware/"):
                continue
            delta, baseline, staged = delta_over(tmp_path / path.stem, EXAMPLES_BASIC_MODEL, remove_file(relative))

            assert safety_verdict(delta, baseline, staged=staged).changes == (), relative


# The four cancellations, end to end


#: ``Cons2.rSig2``'s standing measure, the text an identical declaration elsewhere
#: must not cancel.
_STANDING_MEASURE = "A watchdog on the plain channel."


def _unlink(component: str, requirement: str) -> dict[str, Any]:
    """The removal of a component's own ``satisfies`` member naming *requirement* at version 1."""
    return {
        "operation": "remove",
        "address": {
            "layer": "swc",
            "element": component,
            "path": [{"field": "satisfies"}, {"member": f"{requirement}@1"}],
        },
    }


def _rate(interface: str, element: str, level: str | None) -> dict[str, Any]:
    return {
        "operation": "update",
        "address": {
            "layer": "interfaces",
            "element": interface,
            "path": [{"field": "data_elements"}, {"member": element}, {"field": "asil"}],
        },
        "value": level,
    }


def _add_component(name: str, **fields: Any) -> list[dict[str, Any]]:
    return [
        {
            "operation": "create",
            "address": {"layer": "swc", "element": name},
            "value": {
                "name": name,
                "group": "app",
                "type": "application",
                "description": f"{name}, created whole.",
                "runnables": [{"name": "Work", "events": [{"type": "timing", "period": 0.02}]}],
                "handle_termination_and_restart": "no_support",
                "satisfies": ["REQ-2@1"],
                **fields,
            },
        },
        {
            "operation": "create",
            "address": {"layer": "compositions", "element": "Root", "path": [{"field": "members"}, {"member": name}]},
            "value": {"name": name, "type": name},
        },
    ]


def _add_measured_port(component: str, port: str, interface: str, measures: dict[str, str]) -> dict[str, Any]:
    return {
        "operation": "create",
        "address": {"layer": "swc", "element": component, "path": [{"field": "ports"}, {"member": port}]},
        "value": {"name": port, "direction": "require", "interface": interface, "measures": measures},
    }


_DROP_CONS_PORT = {
    "operation": "remove",
    "address": {"layer": "swc", "element": "Cons", "path": [{"field": "ports"}, {"member": "rSig"}]},
}


class TestNothingCancelsAWeakeningExceptARename:
    """Nothing cancels a weakening except a rename, measured through ``handle_request``.

    Model-wide totals let an unrelated element carrying the same key spend a
    question (F1-F4 each committed with the host shown nothing). The comparison
    is per owner, and only a ``remove``/``create`` pair identical up to identity
    is exempt. Each case states its control and its bundle, so a uniformly
    silent guard fails.
    """

    @staticmethod
    def _two_requirements_over_one_deriving_component(model: Path) -> None:
        """``Cons`` derives its level from two requirements, at D and B, in a task of its own.

        Its own task keeps the withdrawal from also making ``T`` mixed.
        """
        component = read_yaml(model / "swc" / "app" / "Cons.yaml")
        del component["asil"]
        # Cons names the two requirements, and no longer REQ-1.
        component["satisfies"] = ["REQ-A@1", "REQ-B@1"]
        write_yaml(model / "swc" / "app" / "Cons.yaml", component)
        for requirement_id, level in (("REQ-A", "D"), ("REQ-B", "B")):
            write_yaml(
                model / "requirements" / f"{requirement_id}.yaml",
                {
                    "id": requirement_id,
                    "title": f"{requirement_id} allocates ASIL {level} to Cons",
                    "description": "Cons declares no level of its own and derives the maximum of these two.",
                    "req_type": "req",
                    "version": 1,
                    "source": "architecture",
                    "asil": level,
                },
            )
        task = read_yaml(model / "tasks" / "T.yaml")
        task["runnables"] = [held for held in task["runnables"] if held["swc"] != "Cons"]
        write_yaml(model / "tasks" / "T.yaml", task)
        write_yaml(
            model / "tasks" / "T2.yaml",
            {
                "name": "T2",
                "period": 0.01,
                "priority": 2,
                "partition": "PARTITION0",
                "wcet": "100us",
                "description": "Cons alone.",
                "runnables": [{"swc": "Cons", "runnable": "Consume"}],
            },
        )

    def test_F1_a_withdrawal_that_leaves_a_LOWER_allocation_standing(self, tmp_path: Path) -> None:
        """Unlinking ``REQ-A`` drops ``Cons`` from D to B with ``REQ-B`` still standing, and asks.

        Neither model reports a finding, so pass D admits it.
        """
        status, shown = self._committed(tmp_path, [_unlink("Cons", "REQ-A")])

        assert status == "committed"
        assert shown == [("lower_allocation", "Cons", "satisfies", "REQ-A@1", None)]

    def test_F1_control_the_same_withdrawal_where_nothing_else_allocates(self, tmp_path: Path) -> None:
        """With ``REQ-B`` absent the identical edit commits too, and is asked about the same way.

        Nothing else refuses the removal (the model carries only
        ``trace.requirement-unallocated``, a warning), so the question is the
        only thing between the withdrawal and the disk.
        """

        def prepare(model: Path) -> None:
            self._two_requirements_over_one_deriving_component(model)
            (model / "requirements" / "REQ-B.yaml").unlink()
            component = read_yaml(model / "swc" / "app" / "Cons.yaml")
            component["satisfies"] = ["REQ-A@1"]
            write_yaml(model / "swc" / "app" / "Cons.yaml", component)
            assign_uuids(model)

        status, shown = committed_with(tmp_path, [_unlink("Cons", "REQ-A")], prepare)

        assert (status, shown) == ("committed", [("lower_allocation", "Cons", "satisfies", "REQ-A@1", None)])
        after = check_cross_layer_consistency(str(tmp_path / "model"))
        assert after.consistent is True
        assert after.records == ()
        assert [(record.rule, [subject.element for subject in record.subjects]) for record in after.warnings] == [
            ("trace.requirement-unallocated", ["REQ-A"]),
        ]

    def test_F2_a_withdrawal_bundled_with_an_unrelated_STRENGTHENING(self, tmp_path: Path) -> None:
        """Un-rating one element beside rating another at the same level renders the withdrawal alone."""
        alone = committed_with(tmp_path / "alone", [_rate("ISig", "hi", None)])
        bundled = committed_with(tmp_path / "bundled", [_rate("ISig", "hi", None), _rate("ISig2", "plain", "D")])

        assert alone == ("committed", [("lower_allocation", "ISig.hi", "asil", "D", None)])
        assert bundled == alone

    def test_F3_a_removed_bearer_bundled_with_an_unrelated_creation_of_the_same_level(self, tmp_path: Path) -> None:
        """Removing an ASIL-D component beside creating a different one at D still asks.

        The two differ beyond their names, so :func:`_detect_renames` pairs nothing.
        """
        alone = committed_with(tmp_path / "alone", drop_component("Aux1"))
        bundled = committed_with(tmp_path / "bundled", drop_component("Aux1") + _add_component("Fresh", asil="D"))

        assert alone == ("committed", [("lower_allocation", "Aux1", "asil", "D", None)])
        assert bundled == alone

    def test_F4_a_measured_consumption_moved_from_one_component_to_another(self, tmp_path: Path) -> None:
        """A measured consumption moved from ``Cons`` to ``Prod`` asks about both ends."""
        measure = {"lo": "End-to-end protection profile 4."}
        added = _add_measured_port("Prod", "rSigNew", "ISig", measure)
        withdrawn = committed_with(tmp_path / "withdrawn", [_DROP_CONS_PORT])
        declared = committed_with(tmp_path / "declared", [added])
        both = committed_with(tmp_path / "both", [_DROP_CONS_PORT, added])

        assert withdrawn == ("committed", [("lower_allocation", "Cons.rSig", "measures", ["lo"], None)])
        assert declared == ("committed", [("declare_measure", "Prod.rSigNew", "measures", None, measure)])
        assert both == ("committed", [withdrawn[1][0], declared[1][0]])

    def test_a_switch_bundled_with_an_identically_TEXTED_declaration(self, tmp_path: Path) -> None:
        """Rating ``ISig2.plain`` makes ``Cons2.rSig2``'s map live; a same-text declaration elsewhere cancels nothing.

        The identical-text bundle renders what the different-text control renders.
        """
        switch = ("declare_measure", "Cons2.rSig2", "measures", None, {"plain": _STANDING_MEASURE})
        alone = committed_with(tmp_path / "alone", [_rate("ISig2", "plain", "A")])
        same = committed_with(
            tmp_path / "same",
            [_rate("ISig2", "plain", "A"), _add_measured_port("Prod", "r2", "ISig2", {"plain": _STANDING_MEASURE})],
        )
        other = committed_with(
            tmp_path / "other",
            [_rate("ISig2", "plain", "A"), _add_measured_port("Prod", "r2", "ISig2", {"plain": "Another text."})],
        )

        assert alone == ("committed", [switch])
        assert same == (
            "committed",
            [("declare_measure", "Prod.r2", "measures", None, {"plain": _STANDING_MEASURE}), switch],
        )
        assert [row[:3] for row in same[1]] == [row[:3] for row in other[1]]

    def test_a_QM_component_joining_a_task_that_already_carries_an_argument(self, tmp_path: Path) -> None:
        """The coexistence half of the same switch, per task rather than per port."""

        def prepare(model: Path) -> None:
            task = read_yaml(model / "tasks" / "T.yaml")
            task["coexistence"] = "Written ahead of a re-rating; partitioned by the OS."
            write_yaml(model / "tasks" / "T.yaml", task)
            write_yaml(
                model / "swc" / "app" / "Plain.yaml",
                {
                    "name": "Plain",
                    "type": "application",
                    "description": "A QM component.",
                    "asil": "QM",
                    "runnables": [{"name": "PlainWork", "events": [{"type": "timing", "period": 0.01}]}],
                    "handle_termination_and_restart": "no_support",
                    "satisfies": ["REQ-2@1"],
                },
            )
            composition = read_yaml(model / "compositions" / "Root.yaml")
            composition["members"].append({"name": "Plain", "type": "Plain"})
            write_yaml(model / "compositions" / "Root.yaml", composition)

        status, shown = committed_with(
            tmp_path,
            [
                {
                    "operation": "create",
                    "address": {
                        "layer": "tasks",
                        "element": "T",
                        "path": [
                            {"field": "runnables"},
                            {"member": {"swc": "Plain", "runnable": "PlainWork"}},
                        ],
                    },
                    "value": {"swc": "Plain", "runnable": "PlainWork"},
                }
            ],
            prepare,
        )

        assert status == "committed"
        assert [row[:3] for row in shown] == [("declare_coexistence", "T", "coexistence")]

    def test_the_one_exemption_is_a_rename_and_it_survives_bundling(self, tmp_path: Path) -> None:
        """A nil rename asks nothing and cancels nothing: it exempts itself alone."""
        # `Aux1`'s own document under a new name, with the `group` every created
        # component needs. Any other difference makes the pair two movements.
        carried = {**CLEAN_PROJECT["model/swc/app/Aux1.yaml"], "name": "AuxRenamed", "group": "app"}
        renamed = drop_component("Aux1") + [
            {"operation": "create", "address": {"layer": "swc", "element": "AuxRenamed"}, "value": carried},
            {
                "operation": "create",
                "address": {
                    "layer": "compositions",
                    "element": "Root",
                    "path": [{"field": "members"}, {"member": "AuxRenamed"}],
                },
                "value": {"name": "AuxRenamed", "type": "AuxRenamed"},
            },
        ]
        alone = committed_with(tmp_path / "alone", renamed)
        bundled = committed_with(tmp_path / "bundled", renamed + [_DROP_CONS_PORT])

        assert alone == ("committed", [])
        assert bundled == ("committed", [("lower_allocation", "Cons.rSig", "measures", ["lo"], None)])

    def _committed(
        self, tmp_path: Path, operations: list[dict[str, Any]]
    ) -> tuple[str | None, list[tuple[str, str, str, Any, Any]]]:
        return committed_with(tmp_path, operations, self._two_requirements_over_one_deriving_component)


class TestAnAmbiguousRenamePairingAsks:
    """An ambiguous rename pairing is no rename: both removals ask.

    Pairing greedily in delta order would let a crosswise rename withdrawing a
    level commit with the host shown nothing. Uniqueness is decidable from the
    delta alone (:func:`~swcraft_tools.editing.safety_guard._detect_renames`);
    it over-asks on a crosswise rename and never goes quiet. Here two twins,
    identical including their links, are both renamed while the two
    requirements swap levels.
    """

    def test_the_crosswise_rename_asks_about_both_removals_and_never_nothing(self, tmp_path: Path) -> None:
        """The crosswise rename asks about both component removals.

        Asserted on the two as a set: ``RA``'s own D -> B line would make a
        non-empty check pass without them.
        """
        status, shown, _ = committed_with_notes(tmp_path, crosswise_rename_pairs(), twin_rename_pairs)

        assert status == "committed"
        components = {row for row in shown if row[1] in {"A", "B"}}
        assert components == {
            ("lower_allocation", "A", "asil", "D", None),
            ("lower_allocation", "B", "asil", "D", None),
        }, f"the crosswise rename must ask about BOTH removed twins; the host was shown {shown}"

    def test_the_verdict_says_the_pairing_was_ambiguous(self, tmp_path: Path) -> None:
        """The verdict notes that the guard could not tell which renamed element became which."""
        _, _, notes = committed_with_notes(tmp_path, crosswise_rename_pairs(), twin_rename_pairs)

        assert len(notes) == 1
        assert "no rename was recognised" in notes[0]
        assert "A, B were removed and C, D created" in notes[0]
        assert "layer 'swc'" in notes[0]

    def test_the_note_is_rendered_under_the_weakenings_and_never_instead_of_them(self, tmp_path: Path) -> None:
        """``render_safety_review`` puts it below the list, neutralized like every other value."""
        from swcraft_tools.editing.review import render_safety_review

        captured: list[str] = []

        def review(proposal: Any) -> ApprovalDecision:
            captured.append(render_safety_review(proposal))
            return ApprovalDecision(
                change_set_id=proposal.change_set_id,
                baseline=proposal.baseline,
                approved=True,
                safety_approved=False,
            )

        from swcraft_tools.editing.engine import HostChannel, handle_request

        clean_project(tmp_path, twin_rename_pairs)
        token = handle_request({"operation": "discover"}, project=str(tmp_path))["baseline"]
        handle_request(
            {
                "operation": "change_set",
                "baseline": token,
                "intent": "crosswise",
                "operations": crosswise_rename_pairs(),
            },
            project=str(tmp_path),
            host=HostChannel(review=review),
        )

        message = captured[0]
        lines = message.splitlines()
        note_at = next(index for index, line in enumerate(lines) if line.startswith("  note: "))
        weakenings = [index for index, line in enumerate(lines) if line.startswith("  - ")]
        assert weakenings and note_at > max(weakenings)
        assert lines[-1] == "Approve the weakening as well?"

    def test_a_UNIQUE_pairing_is_still_a_rename(self, tmp_path: Path) -> None:
        """One twin renamed and the other left alone pairs uniquely: no question and no note."""
        operations: list[dict[str, Any]] = [
            {"operation": "remove", "address": {"layer": "swc", "element": "A"}},
            {
                "operation": "create",
                "address": {"layer": "swc", "element": "C"},
                "value": {"name": "C", "group": "app", **RENAME_TWIN_BODY},
            },
            {
                "operation": "remove",
                "address": {
                    "layer": "compositions",
                    "element": "Root",
                    "path": [{"field": "members"}, {"member": "A"}],
                },
            },
            {
                "operation": "create",
                "address": {
                    "layer": "compositions",
                    "element": "Root",
                    "path": [{"field": "members"}, {"member": "C"}],
                },
                "value": {"name": "C", "type": "C"},
            },
        ]
        status, shown, notes = committed_with_notes(tmp_path, operations, twin_rename_pairs)

        assert (status, shown, notes) == ("committed", [], ())

    def test_the_pairing_itself_refuses_the_ambiguous_shape_and_keeps_the_unique_one(self) -> None:
        """``_detect_renames`` pairs nothing in an ambiguous group and still pairs a unique one beside it.

        Every host calls ``check_change_set_safety`` with a delta, so the rule is
        asserted on the function; ambiguity is per content shape.
        """
        from swcraft_tools.editing.safety_guard import _detect_renames

        twin = {"type": "application", "description": "twin", "runnables": []}
        other = {"type": "application", "description": "not a twin", "runnables": []}
        delta = [
            delta_entry("remove", terse_address("swc", "A"), before={"name": "A", **twin}),
            delta_entry("remove", terse_address("swc", "B"), before={"name": "B", **twin}),
            delta_entry("remove", terse_address("swc", "X"), before={"name": "X", **other}),
            delta_entry("create", terse_address("swc", "C"), after={"name": "C", **twin}),
            delta_entry("create", terse_address("swc", "D"), after={"name": "D", **twin}),
            delta_entry("create", terse_address("swc", "Y"), after={"name": "Y", **other}),
        ]

        renames = _detect_renames(delta)

        assert dict(renames.forward) == {("element", "swc", "X"): "Y"}
        assert dict(renames.backward) == {("element", "swc", "Y"): "X"}
        assert len(renames.ambiguities) == 1
        ambiguity = renames.ambiguities[0]
        assert (ambiguity.removals, ambiguity.creations) == (("A", "B"), ("C", "D"))
        assert "A, B were removed and C, D created" in ambiguity.note()

    # -- the note is scoped to groups a question consults ---------------------

    @staticmethod
    def _twin_types(model: Path) -> None:
        """Two data types identical but for the name — an ambiguous group nothing consults."""
        for name in ("t1", "t2"):
            write_model_element(
                model,
                {"name": name, "kind": "base_type", "size": 16, "encoding": "NONE", "native_declaration": "uint16_t"},
            )

    @staticmethod
    def _swap_the_twin_types() -> list[dict[str, Any]]:
        """``t1``/``t2`` out, ``t3``/``t4`` in: a pairing that is ambiguous and irrelevant."""
        operations: list[dict[str, Any]] = [
            {"operation": "remove", "address": {"layer": "base_types", "element": name}} for name in ("t1", "t2")
        ]
        operations.extend(
            {
                "operation": "create",
                "address": {"layer": "base_types", "element": name},
                "value": {
                    "name": name,
                    "kind": "base_type",
                    "size": 16,
                    "encoding": "NONE",
                    "native_declaration": "uint16_t",
                },
            }
            for name in ("t3", "t4")
        )
        return operations

    def test_an_ambiguous_group_no_owner_is_keyed_on_says_nothing(self, tmp_path: Path) -> None:
        """An ambiguous ``base_types`` group, which no safety reading consults, renders no note.

        The note never claims removals were asked about when none was. The
        bundled real weakening is still reported.
        """

        def prepare(model: Path) -> None:
            twin_rename_pairs(model)
            self._twin_types(model)

        operations = [
            {
                "operation": "update",
                "address": {"layer": "requirements", "element": "RA", "path": [{"field": "asil"}]},
                "value": "B",
            },
            *self._swap_the_twin_types(),
        ]
        status, shown, notes = committed_with_notes(tmp_path, operations, prepare)

        assert status == "committed"
        assert shown == [("lower_allocation", "RA", "asil", "D", "B")], (
            f"the bundled weakening must still be asked about; the host was shown {shown}"
        )
        assert notes == (), f"an ambiguity no owner is keyed on must say nothing; the host was shown {notes}"

    def test_the_two_directions_in_one_change_set(self, tmp_path: Path) -> None:
        """Of two ambiguous groups, only the ``swc`` one that suppressed an exemption is noted."""

        def prepare(model: Path) -> None:
            twin_rename_pairs(model)
            self._twin_types(model)

        operations = [*crosswise_rename_pairs(), *self._swap_the_twin_types()]
        status, shown, notes = committed_with_notes(tmp_path, operations, prepare)

        assert status == "committed"
        assert {row for row in shown if row[1] in {"A", "B"}} == {
            ("lower_allocation", "A", "asil", "D", None),
            ("lower_allocation", "B", "asil", "D", None),
        }
        assert len(notes) == 1, f"exactly one of the two ambiguous groups is worth a note; got {notes}"
        assert "layer 'swc'" in notes[0]
        assert "base_types" not in notes[0]

    def test_the_owner_family_table_names_every_shape_the_accessors_are_asked_about(self) -> None:
        """``_AMBIGUITY_OWNER_FAMILIES`` equals the ``_Renames`` accessor call sites, read off the AST.

        A new consulted shape adds a call, not a row, and would silence the note.
        **Does not reach** non-literal arguments: a call built from a variable
        fails here rather than passing.
        """
        from swcraft_tools.editing.safety_guard import _AMBIGUITY_OWNER_FAMILIES

        source = Path(safety_guard.__file__).read_text(encoding="utf-8")
        element_accessors = {"canonical_element", "staged_element"}
        member_accessors = {"canonical_member", "staged_member"}
        called: set[tuple[str, ...]] = set()
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr not in element_accessors | member_accessors:
                continue
            literals = [arg.value if isinstance(arg, ast.Constant) else None for arg in node.args]
            if node.func.attr in element_accessors:
                assert isinstance(literals[0], str), f"{node.func.attr} is called with a non-literal layer"
                called.add(("element", literals[0]))
            else:
                assert isinstance(literals[0], str) and isinstance(literals[2], str), (
                    f"{node.func.attr} is called with a non-literal layer or field"
                )
                called.add(("member", literals[0], literals[2]))

        assert called == set(_AMBIGUITY_OWNER_FAMILIES), (
            "_AMBIGUITY_OWNER_FAMILIES and the shapes the comparison actually consults have drifted: "
            f"called {sorted(called)}, declared {sorted(_AMBIGUITY_OWNER_FAMILIES)}"
        )

    def test_the_connection_witnessed_family_reads_no_rename(self) -> None:
        """``_stubbed_connections`` and its note take no ``renames`` and call no ``_Renames`` method.

        An exact connector or delegation rename keeps its ports, so the family
        needs no rename reading. Neither function reads an attribute named
        ``renames`` or takes a parameter annotated ``_Renames``, and no field of the
        ``_StubReading`` it takes is named ``renames`` or annotated ``_Renames``.
        **Does not reach** a rename reading arriving other than by a method call, a
        parameter, a closure, an attribute named ``renames`` or a ``_StubReading``
        field, nor a ``_Renames`` behind an alias of the type.
        """
        from swcraft_tools.editing.safety_guard import _Renames, _StubReading

        assert "renames" not in {field.name for field in dataclasses.fields(_StubReading)}
        assert not [field.name for field in dataclasses.fields(_StubReading) if "_Renames" in str(field.type)]
        accessors = {name for name in vars(_Renames) if not name.startswith("__")}
        tree = ast.parse(Path(safety_guard.__file__).read_text(encoding="utf-8"))
        functions = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name in {"_stubbed_connections", "_connection_note"}
        }
        assert set(functions) == {"_stubbed_connections", "_connection_note"}
        for name, function in functions.items():
            parameters = {argument.arg for argument in function.args.args + function.args.kwonlyargs}
            assert "renames" not in parameters, name
            annotations = [
                ast.unparse(argument.annotation)
                for argument in function.args.args + function.args.kwonlyargs
                if argument.annotation is not None
            ]
            assert not [text for text in annotations if "_Renames" in text], name
            named = {node.id for node in ast.walk(function) if isinstance(node, ast.Name)}
            assert "renames" not in named, name
            attributes = {node.attr for node in ast.walk(function) if isinstance(node, ast.Attribute)}
            assert "renames" not in attributes, name
            called = {
                node.func.attr
                for node in ast.walk(function)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            }
            assert not called & accessors, (name, sorted(called & accessors))


class TestAttributionNamesTheEntryAndNeverDecides:
    """The comparison decides; attribution only names the entry, and fails closed without a branch.

    Answering "no owner" would silently drop a candidate.
    """

    @staticmethod
    def _owners(change: Any, layer: str = "swc") -> tuple[Any, ...]:
        from swcraft_tools.editing.safety_guard import _owners_of

        entry = delta_entry("update", terse_address(layer, "Whatever", "asil"), before="D", after="QM")
        empty = baseline_snapshot(())
        return _owners_of(entry, change, empty, empty)

    def test_a_kind_the_dispatch_has_no_branch_for_fails_closed(self) -> None:
        """A kind the dispatch has no branch for raises.

        A ``hardware`` kind is a real enum member this dispatch has no branch
        for, since ``hardware`` never reaches the comparison.
        """
        change = legacy_authorization.SafetyChange(
            legacy_authorization.SafetyChangeKind.RAISE_THRESHOLD, "RAM0", "threshold", 0.8, 0.95
        )

        with pytest.raises(legacy_authorization.SafetyClassificationError, match="no owner for safety change kind"):
            self._owners(change)

    def test_a_sixth_classified_layer_fails_closed_too(self) -> None:
        """The other half of the same rule: a layer added to one table and not the other."""
        change = legacy_authorization.SafetyChange(
            legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION, "Whatever", "asil", "D", "QM"
        )

        with pytest.raises(legacy_authorization.SafetyClassificationError, match="no owner for a lowered allocation"):
            self._owners(change, layer="connectors")


class TestNoVerdictIsDecidedWithoutTheStagedModel:
    """No verdict is decided without the staged model, and no case asserts an arm alone.

    The guard refuses a delta with any entry outside ``hardware`` without the
    staged model. Every guard behaviour is asserted through
    :func:`safety_verdict` with ``staged=`` or through ``handle_request``: an arm
    asserted alone can hide a gate overruling it. This class, about the refusal
    itself, is the one exemption.

    **Reach.** The first gate reads every :func:`safety_verdict` call in this
    family (:data:`AUTHORIZATION_FAMILY`), in both spellings. The second
    forbids the per-layer arm classifiers, their dispatch and ``_decide``.
    Deliberately **outside** it:
    ``_detect_renames`` (the one exemption, asserted directly), ``_owners_of``
    (whose cases assert it raises) and the ``validator`` record builders (the
    rules, not the guard).
    """

    def test_a_non_hardware_entry_without_the_staged_model_is_refused(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        delta = [delta_entry("update", terse_address("swc", "ExampleSWC", "asil"), before="D", after="QM")]

        with pytest.raises(legacy_authorization.SafetyClassificationError, match="staged model"):
            safety_verdict(delta, baseline_snapshot(hardware))

    def test_an_entry_no_arm_looks_at_is_refused_just_the_same(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        """The refusal is keyed on the layer, not on whether an arm fires.

        An entry no arm looks at can still make a standing argument live.
        """
        delta = [delta_entry("update", terse_address("tasks", "Task_10ms", "priority"), before=1, after=2)]

        with pytest.raises(legacy_authorization.SafetyClassificationError, match="staged model"):
            safety_verdict(delta, baseline_snapshot(hardware))

    def test_a_hardware_only_delta_still_needs_none(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        """A hardware-only delta needs no staged model: no ``hardware`` value reaches a safety rule."""
        delta = [delta_entry("update", terse_address("hardware", "CORE0", "threshold"), before=0.7, after=0.9)]

        assert safety_verdict(delta, baseline_snapshot(hardware)).is_safety_act is True

    def test_a_partition_entry_without_the_staged_model_is_refused(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        """A partition's level and argument are the comparison's, which needs both models."""
        baseline = baseline_snapshot(
            (*hardware, Partition(name="PARTITION0", kind="partition", core="CORE0", asil="B"))
        )
        delta = [delta_entry("update", terse_address("hardware", "PARTITION0", "asil"), before="B", after="A")]

        with pytest.raises(legacy_authorization.SafetyClassificationError, match="staged model"):
            safety_verdict(delta, baseline)

    def test_a_hardware_entry_at_an_element_the_baseline_lacks_is_refused_without_it(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
    ) -> None:
        """A created element may be a partition, and only the staged model can say."""
        delta = [
            delta_entry("create", terse_address("hardware", "P_New"), after={"name": "P_New", "kind": "partition"})
        ]

        with pytest.raises(legacy_authorization.SafetyClassificationError, match="staged model"):
            safety_verdict(delta, baseline_snapshot(hardware))

    def test_no_case_in_this_module_asks_for_a_verdict_without_it(self) -> None:
        """Every :func:`safety_verdict` call in this family outside this class passes ``staged=``.

        Hardware calls included. Both spellings are read: the bare name and the
        attribute form, which reading ``ast.Name`` alone would miss.
        """
        offenders: list[str] = []
        # Top-level nodes only: the exemption is the class's.
        for path, node in (
            (path, node) for path in AUTHORIZATION_FAMILY for node in ast.parse(path.read_text(encoding="utf-8")).body
        ):
            if isinstance(node, ast.ClassDef) and node.name == type(self).__name__:
                continue
            for call in ast.walk(node):
                if not isinstance(call, ast.Call):
                    continue
                # The bare name AND the attribute form: `_m.safety_verdict(...)`
                # is a real spelling here, and `ast.Name` alone missed it.
                called = getattr(call.func, "id", None) or getattr(call.func, "attr", None)
                if called != "safety_verdict":
                    continue
                if "staged" not in {keyword.arg for keyword in call.keywords}:
                    offenders.append(f"{path.name}::{getattr(node, 'name', '<module>')}:{call.lineno}")

        assert offenders == []

    def test_no_case_reaches_past_the_verdict_to_an_arm(self) -> None:
        """No case names an arm classifier, their dispatch or ``_decide``: no arm is tested alone.

        The deliberate exceptions are listed in the class docstring.
        """
        forbidden = {
            "_shape_verdict",
            "_classify_outside_hardware",
            "classify_outside_hardware",
            "_classify_swc",
            "_classify_port_interior",
            "_classify_tasks",
            "_classify_requirements",
            "_classify_interfaces",
            *(name for name in vars(safety_guard) if name.startswith("_decide")),
        }
        trees = [ast.parse(path.read_text(encoding="utf-8")) for path in AUTHORIZATION_FAMILY]
        # Read off the AST and not off the text, so the prose above may name
        # what the code may not reach for.
        reached = sorted(
            {
                node.id
                for tree in trees
                for node in ast.walk(tree)
                if isinstance(node, ast.Name) and node.id in forbidden
            }
            | {
                node.attr
                for tree in trees
                for node in ast.walk(tree)
                if isinstance(node, ast.Attribute) and node.attr in forbidden
            }
            | {
                alias.asname or alias.name
                for tree in trees
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom)
                for alias in node.names
                if (alias.asname or alias.name) in forbidden
            }
        )

        assert reached == [], (
            "an arm's answer is not a guard behaviour: assert `safety_verdict(..., staged=...)` "
            "or drive the case through `handle_request`"
        )

    def test_the_family_is_every_authorization_part_and_the_support_module(self) -> None:
        """:data:`AUTHORIZATION_FAMILY` is the ``test_editing_authorization*.py`` glob plus the support module.

        A part added beside the four without joining the list would fall outside both scans.
        """
        tests = Path(__file__).resolve().parent
        expected = {
            *tests.glob("test_editing_authorization*.py"),
            tests / "support" / "editing_authorization_support.py",
        }

        assert set(AUTHORIZATION_FAMILY) == expected


class TestAStructuralMoveThatRemovesTheHazardIsNotAskedAbout:
    """A structural move that removes the hazard itself closes a finding and asks nothing.

    The named limit, S1-S5: the component no longer produces or consumes the
    signal, or the task no longer mixes levels. Asking here would fire on
    ordinary refactoring. Each case asserts the finding closes, none is
    created and the verdict is empty. Does **not** say the moves are safe:
    ``check-model`` judges the model that remains.
    """

    @staticmethod
    def _edit_port(component: str, port: str, **fields: Any) -> Callable[[Path], None]:
        def edit(root: Path) -> None:
            path = root / "swc" / "safety" / f"{component}.yaml"
            document = read_yaml(path)
            for candidate in document["ports"]:
                if candidate["name"] == port:
                    candidate.update(fields)
            write_yaml(path, document)

        return edit

    @staticmethod
    def _remove_port(component: str, port: str) -> Callable[[Path], None]:
        def edit(root: Path) -> None:
            path = root / "swc" / "safety" / f"{component}.yaml"
            document = read_yaml(path)
            document["ports"] = [candidate for candidate in document["ports"] if candidate["name"] != port]
            write_yaml(path, document)

        return edit

    @staticmethod
    def _keep_only_runnable(task: str, swc: str) -> Callable[[Path], None]:
        def edit(root: Path) -> None:
            path = root / "tasks" / f"{task}.yaml"
            document = read_yaml(path)
            document["runnables"] = [ref for ref in document["runnables"] if ref["swc"] == swc]
            write_yaml(path, document)

        return edit

    @pytest.mark.parametrize(
        ("edit", "closes"),
        [
            pytest.param(
                _edit_port.__func__("SpeedSensor", "pSafety", direction="require"),
                "safety.provider-below-element",
                id="S1-provide-port-flipped-to-require",
            ),
            pytest.param(
                _edit_port.__func__("SpeedSensor", "pSafety", interface="IPlainSignals"),
                "safety.provider-below-element",
                id="S2-provide-port-re-pointed-at-a-lower-rated-interface",
            ),
            pytest.param(
                _remove_port.__func__("SpeedSensor", "pSafety"),
                "safety.provider-below-element",
                id="S3-unmeasured-provide-port-removed",
            ),
            pytest.param(
                _keep_only_runnable.__func__("Task_Mixed", "TorqueLimiter"),
                # The move also empties `P_Mixed` of its two lower components, so
                # their two partition findings close with the task's.
                {"safety.task-mixed-asil": 1, "safety.component-below-partition": 2},
                id="S4-runnable-references-removed-until-one-level-remains",
            ),
            pytest.param(
                _edit_port.__func__("PlainWorker", "rPlain", direction="provide"),
                "safety.consumer-above-element",
                id="S5-unmeasured-require-port-flipped-to-provide",
            ),
        ],
    )
    def test_the_finding_closes_and_the_guard_is_silent(
        self, tmp_path: Path, edit: Callable[[Path], None], closes: str | dict[str, int]
    ) -> None:
        before = findings_after(tmp_path / "before", lambda root: None)
        after = findings_after(tmp_path / "after", edit)

        # Counted: the fixture mints two findings of some of these rules.
        expected = {closes: 1} if isinstance(closes, str) else closes
        assert dict(Counter(before) - Counter(after)) == expected, (before, after)
        assert not Counter(after) - Counter(before), "the move must remove the hazard and create nothing"

        delta, baseline, staged = safety_fixture_delta(tmp_path / "delta", edit)
        verdict = safety_verdict(delta, baseline, staged=staged)

        assert verdict.changes == (), verdict.changes
        assert not verdict.is_safety_act
