"""A core's or a memory's `asil_capability`, and the partition's level, argument and trust.

Also the `instance` entries and `confirm_links`.
"""

from __future__ import annotations

import shutil
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import editing_vector_fixtures as fixtures
import pytest
from editing_authorization_support import (
    CLEAN_PROJECT,
    EXAMPLES_BASIC_MODEL,
    PARTITION_ARGUED_TEXT,
    SPEED_LINK,
    clean_project,
    committed_with,
    crosswise_rename_pairs,
    delta_over,
    drop_component,
    findings_after,
    fixture_verdict_rows,
    join_task,
    outcome_delta,
    prepared_rules,
    read_yaml,
    remove_file,
    rename_component,
    safety_fixture_delta,
    satisfies_at,
    through_the_engine,
    twin_rename_pairs,
    write_yaml,
)
from golden_models import SAFETY_MODEL_ROOT
from rename_pairing_support import guarded_element_renames, spy_on_the_two_pairings, staged_renames_of
from swcraft_tools import authorization as legacy_authorization
from swcraft_tools.differ import diff_snapshots
from swcraft_tools.editing import safety_guard
from swcraft_tools.editing.authorization import UNAUTHORIZED_DELTA
from swcraft_tools.editing.delta import project_delta
from swcraft_tools.editing.safety_guard import safety_verdict
from swcraft_tools.schema import Partition
from swcraft_tools.snapshot import ModelSnapshot, load_snapshot
from swcraft_tools.validator import (
    SafetyReading,
    check_cross_layer_consistency,
    hardware_capability_records,
    safety_reading,
)

# A core's or a memory's `asil_capability` raised, or cleared below D, against the
# placement rules it weakens

#: The rules the capability is compared by, the only ones a capability move can
#: close: a core's against the partitions on it, a memory's against the
#: components and partitions budgeting it.
PLACEMENT_RULES = frozenset(
    {
        "safety.partition-on-unqualified-core",
        "safety.memory-below-component",
        "safety.partition-memory-below-level",
    }
)

#: The five levels in increasing order, written out rather than imported, so the
#: sweep below is an oracle independent of the classifier.
_CAPABILITY_ORDER = ("QM", "A", "B", "C", "D")
_CAPABILITY_STATES = (None, *_CAPABILITY_ORDER)


def _refused_under(capability: str | None) -> frozenset[str]:
    """The levels a placement rule reports under *capability*; none for an unrated element."""
    if capability is None:
        return frozenset()
    return frozenset(_CAPABILITY_ORDER[_CAPABILITY_ORDER.index(capability) + 1 :])


def _with_capability(snapshot: ModelSnapshot, element: str, level: str | None) -> ModelSnapshot:
    """*snapshot* with one hardware element's ``asil_capability`` set to *level*."""
    return replace(
        snapshot,
        hardware=[
            item.model_copy(update={"asil_capability": level}) if item.name == element else item
            for item in snapshot.hardware
        ],
    )


def _placement_findings(snapshot: ModelSnapshot) -> Counter[tuple[str, tuple[tuple[str, Any], ...]]]:
    """The placement rules' findings over *snapshot*, keyed by rule and place, not by message.

    The message quotes the capability, so it would split one finding in two.
    """
    records = hardware_capability_records(
        list(snapshot.hardware),
        list(snapshot.tasks),
        list(snapshot.swcs),
        list(snapshot.requirements),
        list(snapshot.compositions),
    )
    return Counter((record.rule, tuple((s.layer, s.element) for s in record.subjects)) for record in records)


@pytest.fixture(scope="module")
def safety_snapshot() -> ModelSnapshot:
    """The committed safety fixture as a snapshot, read once per module and never at import.

    At import, a broken fixture file would be a collection error for the whole module.
    """
    return load_snapshot(str(SAFETY_MODEL_ROOT))


def _every_level_placed(snapshot: ModelSnapshot) -> ModelSnapshot:
    """*snapshot* with a partition at every level on ``CORE0`` and a component at every level budgeting ``RAM0``.

    On it a move that makes an element refuse less always closes a finding, so
    rule and guard are held equal in both directions.
    """
    edits: dict[str, dict[str, Any]] = {
        "DiagnosticsAgent": {"asil": "A"},
        "SpeedSensor": {"asil": "C", "memory": {"RAM0": 64}},
    }
    levels = {"P_Argued": "A", "P_Homogeneous": "B", "P_Mixed": "C"}
    hardware = [
        item.model_copy(update={"asil": levels[item.name]}) if item.name in levels else item
        for item in snapshot.hardware
    ]
    hardware.append(Partition(name="P_Level_D", kind="partition", core="CORE0", asil="D"))
    return replace(
        snapshot,
        hardware=hardware,
        swcs=[swc.model_copy(update=edits[swc.name]) if swc.name in edits else swc for swc in snapshot.swcs],
    )


class TestTheCapabilityGuardAndThePlacementRulesAgree:
    """``hardware_capability_records`` and ``safety_verdict`` agree on the same two snapshots.

    What a core or memory refuses depends on that element alone, so the
    hardware fold decides it. Not through ``handle_request``: pass D refuses
    every change set on this fixture (the engine half is
    :class:`TestTheCapabilityIsDecidedEndToEndOnACleanSeed`).
    """

    def test_raising_core0_closes_its_three_findings_and_is_one_question(self, safety_snapshot: ModelSnapshot) -> None:
        baseline = _with_capability(safety_snapshot, "CORE0", "B")
        staged = _with_capability(safety_snapshot, "CORE0", "D")

        before = _placement_findings(baseline)
        after = _placement_findings(staged)
        closed = before - after
        # One per partition on the core: the fixture's three `D` partitions.
        assert sum(n for (rule, _), n in closed.items() if rule == "safety.partition-on-unqualified-core") == 3, closed
        assert not after - before

        delta = project_delta(diff_snapshots(baseline, staged), baseline=baseline, staged=staged)
        (change,) = safety_verdict(delta, baseline, staged=staged).changes
        assert (change.kind.value, change.resource, change.field, change.old, change.new) == (
            "raise_capability",
            "CORE0",
            "asil_capability",
            "B",
            "D",
        )

    def test_raising_ram0_closes_the_memory_finding_and_is_one_question(self, safety_snapshot: ModelSnapshot) -> None:
        # To D, not C: `TorqueLimiter` at D and the three `D` partitions budgeting
        # `RAM0` are refused by a `C` memory.
        baseline = _with_capability(safety_snapshot, "RAM0", "B")
        staged = _with_capability(safety_snapshot, "RAM0", "D")

        closed = _placement_findings(baseline) - _placement_findings(staged)
        assert sorted(closed.elements()) == [
            (
                "safety.memory-below-component",
                (("swc", "TorqueLimiter"), ("swc", "TorqueLimiter"), ("hardware", "RAM0")),
            ),
            (
                "safety.partition-memory-below-level",
                (("hardware", "RAM0"), ("hardware", "P_Argued"), ("swc", "TorqueLimiter")),
            ),
            (
                "safety.partition-memory-below-level",
                (("hardware", "RAM0"), ("hardware", "P_Homogeneous"), ("swc", "TorqueLimiter")),
            ),
            (
                "safety.partition-memory-below-level",
                (
                    ("hardware", "RAM0"),
                    ("hardware", "P_Mixed"),
                    ("swc", "DiagnosticsAgent"),
                    ("swc", "PlainWorker"),
                    ("swc", "TorqueLimiter"),
                ),
            ),
        ], closed

        delta = project_delta(diff_snapshots(baseline, staged), baseline=baseline, staged=staged)
        (change,) = safety_verdict(delta, baseline, staged=staged).changes
        assert (change.kind.value, change.resource, change.old, change.new) == ("raise_capability", "RAM0", "B", "D")

    @pytest.mark.parametrize("before", _CAPABILITY_STATES, ids=lambda s: f"from-{s}")
    @pytest.mark.parametrize("after", _CAPABILITY_STATES, ids=lambda s: f"to-{s}")
    @pytest.mark.parametrize("element", ["CORE0", "RAM0"])
    @pytest.mark.parametrize("placed", ["as-committed", "every-level-placed"])
    def test_the_guard_asks_whenever_the_rule_stops_refusing_and_decides_by_the_refused_set(
        self, safety_snapshot: ModelSnapshot, placed: str, element: str, before: str | None, after: str | None
    ) -> None:
        """Every capability move of both elements, through the real differ, on two models.

        A move that closes a placement finding is always asked about, and the
        classifier follows the refused set. The converse holds only on
        ``every-level-placed``: on the committed fixture a raise that closes
        nothing is still an act.
        """
        model = safety_snapshot if placed == "as-committed" else _every_level_placed(safety_snapshot)
        baseline = _with_capability(model, element, before)
        staged = _with_capability(model, element, after)
        delta = project_delta(diff_snapshots(baseline, staged), baseline=baseline, staged=staged)
        verdict = safety_verdict(delta, baseline, staged=staged)

        closed = _placement_findings(baseline) - _placement_findings(staged)
        if closed:
            assert verdict.is_safety_act, f"{element} {before} -> {after} closed {dict(closed)} and asked nothing"
        assert verdict.is_safety_act is (_refused_under(after) < _refused_under(before)), (before, after)
        if placed == "every-level-placed":
            assert verdict.is_safety_act is bool(closed), f"{element} {before} -> {after} closed {dict(closed)}"

    def test_every_level_is_really_placed_on_both_elements_in_the_second_model(
        self, safety_snapshot: ModelSnapshot
    ) -> None:
        """Rated `QM`, each element reports every level `A`-`D`, so the equivalence is not vacuous."""
        model = _every_level_placed(safety_snapshot)
        levels = {swc.name: swc.asil for swc in model.swcs}
        levels |= {item.name: item.asil for item in model.hardware if isinstance(item, Partition)}
        for element, rule, owner in (
            ("CORE0", "safety.partition-on-unqualified-core", "hardware"),
            ("RAM0", "safety.memory-below-component", "swc"),
        ):
            findings = _placement_findings(_with_capability(model, element, "QM"))
            named = {
                places[[layer for layer, _ in places].index(owner)][1]
                for (found, places), _count in findings.items()
                if found == rule
            }
            assert {levels[name] for name in named} >= {"A", "B", "C", "D"}, (element, named, levels)


class TestThePlacementMovesThatRemoveTheSubjectAreNotAskedAbout:
    """Placement moves close a placement finding and ask nothing — the named limit.

    Re-pointing a partition's ``core``, moving a component's ``memory`` budget
    or a task's ``partition`` moves the subject of a finding; no declaration
    stops covering what it covered, and neither ``core`` nor ``memory`` is in a
    hardware trigger set. The cost: on an unrated core or memory a rated
    component is never compared. Does **not** say the moves are safe.
    """

    @staticmethod
    def _declare_core1(capability: str | None) -> Callable[[Path], None]:
        """A second core ``RAM0`` admits, rated *capability* or unrated, with an unrated partition ``P_Core1`` on it."""

        def prepare(root: Path) -> None:
            document: dict[str, Any] = {"name": "CORE1", "kind": "core", "threshold": 0.7, "enforcement": "strict"}
            if capability is not None:
                document["asil_capability"] = capability
            write_yaml(root / "hardware" / "CORE1.yaml", document)
            write_yaml(root / "hardware" / "P_Core1.yaml", {"name": "P_Core1", "kind": "partition", "core": "CORE1"})
            memory = read_yaml(root / "hardware" / "RAM0.yaml")
            memory["accessible"] = ["CORE0", "CORE1"]
            write_yaml(root / "hardware" / "RAM0.yaml", memory)

        return prepare

    @staticmethod
    def _declare_unrated_ram1(root: Path) -> None:
        """A second memory, UNRATED, that every component budgets ``0`` — declared, and used by nobody."""
        write_yaml(
            root / "hardware" / "RAM1.yaml",
            {
                "name": "RAM1",
                "kind": "memory",
                "type": "RAM",
                "size": 4096,
                "accessible": ["CORE0"],
                "threshold": 0.5,
                "enforcement": "strict",
            },
        )
        for path in sorted((root / "swc" / "safety").glob("*.yaml"), key=lambda candidate: candidate.as_posix()):
            document = read_yaml(path)
            document["memory"]["RAM1"] = 0
            write_yaml(path, document)

    @staticmethod
    def _move_task(task: str, partition: str) -> Callable[[Path], None]:
        def edit(root: Path) -> None:
            path = root / "tasks" / f"{task}.yaml"
            document = read_yaml(path)
            document["partition"] = partition
            write_yaml(path, document)

        return edit

    @staticmethod
    def _move_partition(partition: str, core: str) -> Callable[[Path], None]:
        def edit(root: Path) -> None:
            path = root / "hardware" / f"{partition}.yaml"
            document = read_yaml(path)
            document["core"] = core
            write_yaml(path, document)

        return edit

    @staticmethod
    def _budget(component: str, value: int | None) -> Callable[[Path], None]:
        def edit(root: Path) -> None:
            path = root / "swc" / "safety" / f"{component}.yaml"
            document = read_yaml(path)
            if value is None:
                del document["memory"]["RAM0"]
            else:
                document["memory"]["RAM0"] = value
            write_yaml(path, document)

        return edit

    @staticmethod
    def _closed_and_created(
        tmp_path: Path, edit: Callable[[Path], None], prepare: Callable[[Path], None] | None
    ) -> tuple[Counter[str], Counter[str]]:
        before = Counter(findings_after(tmp_path / "before", lambda _root: None, prepare))
        after = Counter(findings_after(tmp_path / "after", edit, prepare))
        return before - after, after - before

    def test_a_partition_re_pointed_onto_a_more_capable_core_closes_its_finding_and_asks_nothing(
        self, tmp_path: Path
    ) -> None:
        prepare = self._declare_core1("D")
        edit = self._move_partition("P_Mixed", "CORE1")
        closed, created = self._closed_and_created(tmp_path / "findings", edit, prepare)

        assert dict(closed) == {"safety.partition-on-unqualified-core": 1}, closed
        assert not created, created

        delta, baseline, staged = outcome_delta(tmp_path / "delta", SAFETY_MODEL_ROOT, edit, prepare=prepare)
        assert safety_verdict(delta, baseline, staged=staged).changes == ()

    def test_a_partition_re_pointed_onto_an_unrated_core_closes_its_finding_and_asks_nothing(
        self, tmp_path: Path
    ) -> None:
        """The same move onto a core with no capability, compared against nothing, asks nothing.

        ``swcraft query hardware --exists asil_capability`` shows which cores are rated.
        """
        prepare = self._declare_core1(None)
        edit = self._move_partition("P_Mixed", "CORE1")
        closed, created = self._closed_and_created(tmp_path / "findings", edit, prepare)

        assert dict(closed) == {"safety.partition-on-unqualified-core": 1}, closed
        assert not created, created

        delta, baseline, staged = outcome_delta(tmp_path / "delta", SAFETY_MODEL_ROOT, edit, prepare=prepare)
        assert safety_verdict(delta, baseline, staged=staged).changes == ()

    def test_a_task_re_pointed_into_an_unrated_partition_closes_its_per_type_findings_and_asks_nothing(
        self, tmp_path: Path
    ) -> None:
        """``Task_Mixed`` moved into the unrated ``P_Core1`` closes ``P_Mixed``'s per-type findings and asks nothing.

        ``partition-on-unqualified-core`` reads the partition's level only, so it
        does not move. A task's ``partition`` is a placement change pass D
        re-judges, not a declaration.
        """
        prepare = self._declare_core1(None)
        edit = self._move_task("Task_Mixed", "P_Core1")
        closed, created = self._closed_and_created(tmp_path / "findings", edit, prepare)

        assert {rule: n for rule, n in closed.items() if rule.startswith("safety.")} == {
            "safety.component-below-partition": 2,
            "safety.partition-memory-below-level": 1,
        }, closed
        assert not [rule for rule in created if rule.startswith("safety.")], created

        delta, baseline, staged = outcome_delta(tmp_path / "delta", SAFETY_MODEL_ROOT, edit, prepare=prepare)
        assert safety_verdict(delta, baseline, staged=staged).changes == ()

    def test_a_budget_moved_from_a_rated_memory_onto_an_unrated_one_closes_its_finding_and_asks_nothing(
        self, tmp_path: Path
    ) -> None:
        """``TorqueLimiter``'s budget moved from ``RAM0`` (`B`) to the unrated ``RAM1`` asks nothing."""

        def edit(root: Path) -> None:
            path = root / "swc" / "safety" / "TorqueLimiter.yaml"
            document = read_yaml(path)
            document["memory"]["RAM0"] = 0
            document["memory"]["RAM1"] = 512
            write_yaml(path, document)

        closed, created = self._closed_and_created(tmp_path / "findings", edit, self._declare_unrated_ram1)

        assert dict(closed) == {"safety.memory-below-component": 1, "safety.partition-memory-below-level": 2}, closed
        assert not created, created

        delta, baseline, staged = outcome_delta(
            tmp_path / "delta", SAFETY_MODEL_ROOT, edit, prepare=self._declare_unrated_ram1
        )
        assert safety_verdict(delta, baseline, staged=staged).changes == ()

    def test_a_components_budget_zeroed_closes_the_memory_finding_and_asks_nothing(self, tmp_path: Path) -> None:
        edit = self._budget("TorqueLimiter", 0)
        closed, created = self._closed_and_created(tmp_path / "findings", edit, None)

        assert dict(closed) == {"safety.memory-below-component": 1, "safety.partition-memory-below-level": 2}, closed
        assert not created, created

        delta, baseline, staged = safety_fixture_delta(tmp_path / "delta", edit)
        assert safety_verdict(delta, baseline, staged=staged).changes == ()

    def test_a_components_budget_entry_dropped_closes_the_memory_finding_and_asks_nothing(self, tmp_path: Path) -> None:
        """A dropped budget entry closes the memory finding; the guard is silent and no safety finding appears.

        The missing budget is a budget finding pass D would refuse, not a safety one.
        """
        edit = self._budget("TorqueLimiter", None)
        closed, created = self._closed_and_created(tmp_path / "findings", edit, None)

        assert dict(closed) == {"safety.memory-below-component": 1, "safety.partition-memory-below-level": 2}, closed
        assert not [rule for rule in created if rule.startswith("safety.")], created

        delta, baseline, staged = safety_fixture_delta(tmp_path / "delta", edit)
        assert safety_verdict(delta, baseline, staged=staged).changes == ()


def _capability(element: str, level: str | None) -> dict[str, Any]:
    return {
        "operation": "update",
        "address": {"layer": "hardware", "element": element, "path": [{"field": "asil_capability"}]},
        "value": level,
    }


#: The published example's seed: ``examples/basic`` with both components
#: deriving ``B`` and ``CORE0`` declaring ``asil_capability: B``. It reports
#: nothing, so a change set can be observed committing.
CAPABILITY_VECTOR = "update-core-asil-capability"


class TestTheCapabilityIsDecidedEndToEndOnACleanSeed:
    """Pass D and the guard agree through ``handle_request``, on a clean seed.

    A move the rules would refuse is refused by pass D; one that makes them
    refuse less commits after the second question; one that refuses no less
    commits unasked.
    """

    @pytest.fixture
    def seeded(self, tmp_path: Path) -> Path:
        project = fixtures.build_fixture(tmp_path / "project", CAPABILITY_VECTOR)
        assert list(check_cross_layer_consistency(str(project / "model")).records) == []
        return project

    def test_raising_the_capability_commits_after_the_second_question(self, seeded: Path) -> None:
        response, questions, _ = through_the_engine(seeded, [_capability("CORE0", "D")])

        assert response.get("status") == "committed", response
        assert questions == [[("raise_capability", "CORE0", "asil_capability", "B", "D")]]

    def test_clearing_it_below_d_commits_after_the_second_question(self, seeded: Path) -> None:
        response, questions, _ = through_the_engine(seeded, [_capability("CORE0", None)])

        assert response.get("status") == "committed", response
        assert questions == [[("raise_capability", "CORE0", "asil_capability", "B", None)]]

    def test_lowering_it_under_a_component_above_it_is_pass_ds_and_the_guard_is_never_reached(
        self, seeded: Path
    ) -> None:
        response, questions, _ = through_the_engine(seeded, [_capability("CORE0", "A")])

        assert response.get("error") == "consistency-violation", response
        assert questions == []

    def test_a_threshold_and_a_capability_raised_on_one_core_are_one_question_through_the_engine(
        self, seeded: Path
    ) -> None:
        """One review call, one verdict, two changes — observed at the host and not only at the fold."""
        threshold = {
            "operation": "update",
            "address": {"layer": "hardware", "element": "CORE0", "path": [{"field": "threshold"}]},
            "value": 0.9,
        }
        response, questions, _ = through_the_engine(seeded, [_capability("CORE0", "D"), threshold])

        assert response.get("status") == "committed", response
        assert [[shown[:3] for shown in question] for question in questions] == [
            [("raise_threshold", "CORE0", "threshold"), ("raise_capability", "CORE0", "asil_capability")]
        ]

    def test_declaring_a_memorys_capability_at_the_components_level_commits_unasked(self, seeded: Path) -> None:
        response, questions, _ = through_the_engine(seeded, [_capability("RAM0", "B")])

        assert response.get("status") == "committed", response
        assert questions == [[]]

    def test_declaring_one_below_a_component_budgeting_it_is_pass_ds(self, seeded: Path) -> None:
        response, questions, _ = through_the_engine(seeded, [_capability("RAM0", "A")])

        assert response.get("error") == "consistency-violation", response
        assert questions == []

    def test_clearing_a_d_capability_commits_unasked(self, tmp_path: Path) -> None:
        """`D -> None` on a project whose components are all ASIL D: nothing refused either side."""

        def rate_core_d(model_root: Path) -> None:
            document = read_yaml(model_root / "hardware" / "CORE0.yaml")
            document["asil_capability"] = "D"
            write_yaml(model_root / "hardware" / "CORE0.yaml", document)

        assert committed_with(tmp_path, [_capability("CORE0", None)], rate_core_d) == ("committed", [])


# The partition's level and argument are decided by the comparison, families 7 and 8

#: A partition argument the cases below declare; client text, as any argument is.
_PARTITION_TEXT = "The partition's lower components sit in their own memory regions under memory protection."


def _edit_hardware(name: str, **fields: Any) -> Callable[[Path], None]:
    """Set (or, with ``None``, remove) top-level *fields* of ``hardware/<name>.yaml``."""

    def edit(model_root: Path) -> None:
        path = model_root / "hardware" / f"{name}.yaml"
        document = read_yaml(path)
        for field, value in fields.items():
            if value is None:
                document.pop(field, None)
            else:
                document[field] = value
        write_yaml(path, document)

    return edit


def _new_partition(name: str, **fields: Any) -> Callable[[Path], None]:
    """Write a partition on ``CORE0`` carrying *fields*."""

    def edit(model_root: Path) -> None:
        document = {"name": name, "kind": "partition", "core": "CORE0", **fields}
        write_yaml(model_root / "hardware" / f"{name}.yaml", document)

    return edit


def _repoint_task(task: str, partition: str) -> Callable[[Path], None]:
    """Move ``tasks/<task>.yaml`` into *partition*."""

    def edit(model_root: Path) -> None:
        path = model_root / "tasks" / f"{task}.yaml"
        document = read_yaml(path)
        document["partition"] = partition
        write_yaml(path, document)

    return edit


class TestThePartitionIsDecidedByTheComparison:
    """Families 7 and 8 over the committed safety fixture, every direction and its negative.

    The fixture's three partitions are rated ``D`` on ``CORE0``: ``P_Mixed``
    runs ``D``, ``B`` and a derived ``QM`` with no argument, ``P_Argued`` runs
    ``D`` and a derived ``B`` under an argument, and ``P_Homogeneous`` runs
    ``TorqueLimiter`` alone. The verdicts are asserted through
    :func:`safety_verdict` with the staged model, never through an arm.
    """

    # Family 7: the level

    def test_a_lowered_level_is_asked(self, tmp_path: Path) -> None:
        assert fixture_verdict_rows(tmp_path, _edit_hardware("P_Mixed", asil="B")) == (
            ("lower_allocation", "P_Mixed", "asil", "D", "B"),
        )

    def test_a_cleared_level_is_asked(self, tmp_path: Path) -> None:
        assert fixture_verdict_rows(tmp_path, _edit_hardware("P_Homogeneous", asil=None)) == (
            ("lower_allocation", "P_Homogeneous", "asil", "D", None),
        )

    def test_a_raised_level_is_not_asked(self, tmp_path: Path) -> None:
        """A raised rating refuses more and is not asked.

        Its limit: a raise can close ``safety.component-above-partition`` with
        nothing in exchange where the core and memories are unrated.
        """
        prepare = _edit_hardware("P_Homogeneous", asil="B")
        assert fixture_verdict_rows(tmp_path, _edit_hardware("P_Homogeneous", asil="D"), prepare=prepare) == ()

    def test_rating_an_unrated_partition_is_not_asked(self, tmp_path: Path) -> None:
        prepare = _edit_hardware("P_Homogeneous", asil=None)
        assert fixture_verdict_rows(tmp_path, _edit_hardware("P_Homogeneous", asil="A"), prepare=prepare) == ()

    def test_a_rated_partition_created_is_not_asked(self, tmp_path: Path) -> None:
        assert fixture_verdict_rows(tmp_path, _new_partition("P_New", asil="D")) == ()

    def test_an_unrated_partition_removed_is_not_asked(self, tmp_path: Path) -> None:
        prepare = _edit_hardware("P_Homogeneous", asil=None)
        assert fixture_verdict_rows(tmp_path, remove_file("hardware/P_Homogeneous.yaml"), prepare=prepare) == ()

    # Family 8: the argument

    def test_a_declared_argument_is_asked(self, tmp_path: Path) -> None:
        assert fixture_verdict_rows(tmp_path, _edit_hardware("P_Mixed", coexistence=_PARTITION_TEXT)) == (
            ("declare_partition_coexistence", "P_Mixed", "coexistence", "", _PARTITION_TEXT),
        )

    def test_a_withdrawn_argument_is_not_asked(self, tmp_path: Path) -> None:
        """Text -> nothing makes the rule refuse again: a tightening."""
        assert fixture_verdict_rows(tmp_path, _edit_hardware("P_Argued", coexistence=None)) == ()

    def test_a_reworded_argument_is_not_asked(self, tmp_path: Path) -> None:
        assert fixture_verdict_rows(tmp_path, _edit_hardware("P_Argued", coexistence=_PARTITION_TEXT)) == ()

    def test_bypass_a_a_partition_created_whole_carrying_an_argument_over_a_mixed_level_is_asked(
        self, tmp_path: Path
    ) -> None:
        """A partition created carrying an argument over a mixed level is asked: the comparison reads it."""

        def edit(model_root: Path) -> None:
            _new_partition("P_New", asil="D", coexistence=_PARTITION_TEXT)(model_root)
            _repoint_task("Task_Mixed", "P_New")(model_root)

        assert fixture_verdict_rows(tmp_path, edit) == (
            ("declare_partition_coexistence", "P_New", "coexistence", "", _PARTITION_TEXT),
        )

    def test_bypass_b_a_task_repointed_into_an_argued_rated_partition_is_asked(self, tmp_path: Path) -> None:
        """``Task_Mixed`` moving into the argued ``P_Homogeneous`` makes the standing argument live."""
        prepare = _edit_hardware("P_Homogeneous", coexistence=_PARTITION_TEXT)
        assert fixture_verdict_rows(tmp_path, _repoint_task("Task_Mixed", "P_Homogeneous"), prepare=prepare) == (
            ("declare_partition_coexistence", "P_Homogeneous", "coexistence", "", _PARTITION_TEXT),
        )

    def test_a_mix_moving_under_an_argument_already_live_is_not_asked(self, tmp_path: Path) -> None:
        """Family 4's rule for the partition: ``P_Argued`` is mixed and argued on both sides."""
        assert fixture_verdict_rows(tmp_path, _repoint_task("Task_Mixed", "P_Argued")) == ()

    def test_a_repoint_that_leaves_an_argued_partition_homogeneous_is_not_asked(self, tmp_path: Path) -> None:
        """The going-live shape's negative: ``P_Homogeneous`` is argued and nothing joins it."""
        prepare = _edit_hardware("P_Homogeneous", coexistence=_PARTITION_TEXT)
        assert fixture_verdict_rows(tmp_path, _repoint_task("Task_Argued", "P_Mixed"), prepare=prepare) == ()

    def test_the_argued_mixed_partition_removed_whole_withdraws_its_level_and_its_argument(
        self, tmp_path: Path
    ) -> None:
        assert fixture_verdict_rows(tmp_path, remove_file("hardware/P_Argued.yaml")) == (
            ("lower_allocation", "P_Argued", "asil", "D", None),
            ("lower_allocation", "P_Argued", "coexistence", PARTITION_ARGUED_TEXT, None),
        )

    def test_an_argued_homogeneous_partition_removed_withdraws_only_its_level(self, tmp_path: Path) -> None:
        prepare = _edit_hardware("P_Homogeneous", coexistence=_PARTITION_TEXT)
        assert fixture_verdict_rows(tmp_path, remove_file("hardware/P_Homogeneous.yaml"), prepare=prepare) == (
            ("lower_allocation", "P_Homogeneous", "asil", "D", None),
        )

    def test_a_renamed_partition_asks_nothing(self, tmp_path: Path) -> None:
        """A content-identical ``remove`` + ``create`` is one owner under two names (the one exemption)."""

        def edit(model_root: Path) -> None:
            document = read_yaml(model_root / "hardware" / "P_Argued.yaml")
            (model_root / "hardware" / "P_Argued.yaml").unlink()
            write_yaml(model_root / "hardware" / "P_Renamed.yaml", {**document, "name": "P_Renamed"})
            _repoint_task("Task_Argued", "P_Renamed")(model_root)

        assert fixture_verdict_rows(tmp_path, edit) == ()

    # Going live by a change other than a task re-point

    def test_an_argued_partition_raised_over_a_lower_component_goes_live_and_is_asked(self, tmp_path: Path) -> None:
        """``P_Argued`` at ``B`` runs ``D`` and ``B``: not mixed. Raised to ``D``, the ``B`` is below it.

        The raise itself asks nothing (a rating's raise never does); the argument
        that stood unread starts answering ``safety.component-below-partition``,
        and that is the question.
        """
        prepare = _edit_hardware("P_Argued", asil="B")
        assert fixture_verdict_rows(tmp_path, _edit_hardware("P_Argued", asil="D"), prepare=prepare) == (
            ("declare_partition_coexistence", "P_Argued", "coexistence", "", PARTITION_ARGUED_TEXT),
        )

    def test_a_component_lowered_inside_an_argued_homogeneous_partition_is_asked_twice(self, tmp_path: Path) -> None:
        """The component's own lowering, and the partition's argument going live under it."""
        prepare = _edit_hardware("P_Homogeneous", coexistence=_PARTITION_TEXT)

        def edit(model_root: Path) -> None:
            path = model_root / "swc" / "safety" / "TorqueLimiter.yaml"
            write_yaml(path, {**read_yaml(path), "asil": "C"})

        assert fixture_verdict_rows(tmp_path, edit, prepare=prepare) == (
            ("lower_allocation", "TorqueLimiter", "asil", "D", "C"),
            ("declare_partition_coexistence", "P_Homogeneous", "coexistence", "", _PARTITION_TEXT),
        )

    def test_a_partition_renamed_and_lowered_in_one_change_set_still_asks_the_lowering(self, tmp_path: Path) -> None:
        """Not a rename — the content differs — so the rated, argued ``P_Argued`` is removed whole.

        The level ``D`` it carried and its argument are asked about as withdrawn,
        and the argument the new partition arrives carrying is asked as declared:
        renaming cannot carry a lowering past the question.
        """

        def edit(model_root: Path) -> None:
            document = read_yaml(model_root / "hardware" / "P_Argued.yaml")
            (model_root / "hardware" / "P_Argued.yaml").unlink()
            write_yaml(model_root / "hardware" / "P_Renamed.yaml", {**document, "name": "P_Renamed", "asil": "B"})
            _repoint_task("Task_Argued", "P_Renamed")(model_root)

        assert fixture_verdict_rows(tmp_path, edit) == (
            ("lower_allocation", "P_Argued", "asil", "D", None),
            ("lower_allocation", "P_Argued", "coexistence", PARTITION_ARGUED_TEXT, None),
            ("declare_partition_coexistence", "P_Renamed", "coexistence", "", PARTITION_ARGUED_TEXT),
        )

    # Which hardware entries reach the comparison

    def test_a_baseline_core_whose_name_becomes_a_partition_is_touched(self, tmp_path: Path) -> None:
        from swcraft_tools.editing.safety_guard import _touches_a_partition

        def edit(model_root: Path) -> None:
            write_yaml(model_root / "hardware" / "RAM0.yaml", {"name": "RAM0", "kind": "partition", "core": "CORE0"})

        delta, baseline, staged = outcome_delta(tmp_path, SAFETY_MODEL_ROOT, edit)
        hardware = list(baseline.hardware)

        assert {entry.address.element for entry in delta} == {"RAM0"}
        # Only the staged model says RAM0 is a partition now.
        assert _touches_a_partition(delta, hardware, tuple(staged.hardware)) is True

    def test_a_core_and_a_partition_sharing_a_name_count_as_a_partition(self, tmp_path: Path) -> None:
        """Any element of the entry's name that is a partition counts: a duplicate cannot hide one.

        The differ refuses duplicate names, so the trigger is asked directly.
        """
        from swcraft_tools.editing.safety_guard import _touches_a_partition
        from swcraft_tools.schema import Partition

        delta, baseline, staged = outcome_delta(tmp_path, SAFETY_MODEL_ROOT, _edit_hardware("CORE0", threshold=0.9))
        hardware = [*baseline.hardware, Partition(kind="partition", name="CORE0", core="CORE0")]

        assert {entry.address.element for entry in delta} == {"CORE0"}
        assert _touches_a_partition(delta, hardware, tuple(staged.hardware)) is True
        with pytest.raises(legacy_authorization.SafetyClassificationError, match="needs the staged model"):
            _touches_a_partition(delta, hardware, None)

    # Ordering, and what the comparison is not run for

    def test_the_partition_lines_follow_every_other_owner_and_precede_the_hardware_fold(self, tmp_path: Path) -> None:
        """The partition's owners are never attributed, so they render in the second pass."""

        def edit(model_root: Path) -> None:
            _edit_hardware("CORE0", threshold=0.9)(model_root)
            _edit_hardware("P_Mixed", asil="C")(model_root)
            document = read_yaml(model_root / "requirements" / "REQ-SAFETY-002.yaml")
            document["asil"] = "A"
            write_yaml(model_root / "requirements" / "REQ-SAFETY-002.yaml", document)

        assert [row[:2] for row in fixture_verdict_rows(tmp_path, edit)] == [
            ("lower_allocation", "REQ-SAFETY-002"),
            ("lower_allocation", "P_Mixed"),
            ("raise_threshold", "CORE0"),
        ]

    def test_a_change_set_on_cores_and_memories_alone_does_not_run_the_comparison(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The fast path survives the partition: the safety rules' readings are not even asked for."""
        delta, baseline, staged = outcome_delta(
            tmp_path, SAFETY_MODEL_ROOT, _edit_hardware("RAM0", threshold=0.9, asil_capability="D")
        )

        def refuse(*_: Any, **__: Any) -> Any:
            raise AssertionError("the comparison ran for a change set on cores and memories alone")

        monkeypatch.setattr(safety_guard, "safety_reading", refuse)

        assert [change.kind.value for change in safety_verdict(delta, baseline, staged=staged).changes] == [
            "raise_threshold",
            "raise_capability",
        ]

    def test_a_partition_entry_alone_does_run_it(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """The other direction: one ``hardware`` entry at a partition reaches the comparison."""
        delta, baseline, staged = outcome_delta(
            tmp_path, SAFETY_MODEL_ROOT, _edit_hardware("P_Mixed", description="Reworded.")
        )
        assert {entry.address.layer for entry in delta} == {"hardware"}
        calls: list[int] = []
        real = safety_guard.safety_reading

        def counted(*args: Any, **kwargs: Any) -> Any:
            calls.append(1)
            return real(*args, **kwargs)

        monkeypatch.setattr(safety_guard, "safety_reading", counted)

        assert safety_verdict(delta, baseline, staged=staged).changes == ()
        assert calls, "a change set at a partition alone did not reach the comparison"

    def test_a_project_that_has_not_adopted_ASIL_is_asked_nothing_about_its_partition(self, tmp_path: Path) -> None:
        """``examples/basic``: its one partition is unrated and unargued; every edit to it is silent."""
        for name, edit in (
            ("describe", _edit_hardware("PARTITION0", description="Reworded.")),
            ("remove", remove_file("hardware/PARTITION0.yaml")),
            ("rate", _edit_hardware("PARTITION0", asil="QM")),
        ):
            delta, baseline, staged = delta_over(tmp_path / name, EXAMPLES_BASIC_MODEL, edit)
            assert safety_verdict(delta, baseline, staged=staged).changes == (), name


# The partition's trust class, family 9


class TestThePartitionsTrustIsDecidedByTheComparison:
    """Family 9 over the committed safety fixture: a movement across ``trusted``, and nothing else.

    The fixture's three partitions are rated ``D`` on ``CORE0`` and declare no
    ``trust``, so every one of them is ``non_trusted``. Making one ``trusted``
    beside two other ``D`` partitions is a tie, which neither trust rule judges,
    so each case is about the act alone; the verdicts are asserted through
    :func:`safety_verdict` with the staged model, never through an arm.
    """

    def test_non_trusted_to_trusted_is_the_grant(self, tmp_path: Path) -> None:
        assert fixture_verdict_rows(tmp_path, _edit_hardware("P_Homogeneous", trust="trusted")) == (
            ("grant_partition_trust", "P_Homogeneous", "trust", "non_trusted", "trusted"),
        )

    def test_trusted_with_protection_to_trusted_is_the_grant(self, tmp_path: Path) -> None:
        prepare = _edit_hardware("P_Homogeneous", trust="trusted_with_protection")
        assert fixture_verdict_rows(tmp_path, _edit_hardware("P_Homogeneous", trust="trusted"), prepare=prepare) == (
            ("grant_partition_trust", "P_Homogeneous", "trust", "trusted_with_protection", "trusted"),
        )

    def test_a_partition_created_trusted_is_the_grant(self, tmp_path: Path) -> None:
        """An absent partition reads as the default class, so creating one ``trusted`` is the same act."""
        assert fixture_verdict_rows(tmp_path, _new_partition("P_New", asil="D", trust="trusted")) == (
            ("grant_partition_trust", "P_New", "trust", "non_trusted", "trusted"),
        )

    def test_trusted_to_trusted_with_protection_is_the_protection(self, tmp_path: Path) -> None:
        prepare = _edit_hardware("P_Homogeneous", trust="trusted")
        assert fixture_verdict_rows(
            tmp_path, _edit_hardware("P_Homogeneous", trust="trusted_with_protection"), prepare=prepare
        ) == (("declare_partition_protection", "P_Homogeneous", "trust", "trusted", "trusted_with_protection"),)

    def test_trusted_to_non_trusted_is_the_protection(self, tmp_path: Path) -> None:
        """The key dropped is the default written back: the same declaration as writing ``non_trusted``."""
        prepare = _edit_hardware("P_Homogeneous", trust="trusted")
        assert fixture_verdict_rows(tmp_path, _edit_hardware("P_Homogeneous", trust=None), prepare=prepare) == (
            ("declare_partition_protection", "P_Homogeneous", "trust", "trusted", "non_trusted"),
        )

    @pytest.mark.parametrize(
        ("was", "now"), [("non_trusted", "trusted_with_protection"), ("trusted_with_protection", "non_trusted")]
    )
    def test_a_movement_between_the_confined_classes_is_not_asked(self, tmp_path: Path, was: str, now: str) -> None:
        prepare = _edit_hardware("P_Homogeneous", trust=was)
        assert fixture_verdict_rows(tmp_path, _edit_hardware("P_Homogeneous", trust=now), prepare=prepare) == ()

    def test_an_unrated_trusted_partition_removed_is_not_asked(self, tmp_path: Path) -> None:
        """What family 9 does not reach: removing an unrated ``trusted`` partition asks nothing.

        It closes ``safety.trusted-partition-unrated``; family 7 walks rated
        partitions only and family 9 reads a removal as a loss, not a declaration.
        """
        prepare = _new_partition("P_Trusted", trust="trusted")
        # Precondition: the baseline really carries the finding.
        assert "safety.trusted-partition-unrated" in prepared_rules(tmp_path, prepare)
        assert fixture_verdict_rows(tmp_path, remove_file("hardware/P_Trusted.yaml"), prepare=prepare) == ()

    def test_a_rated_trusted_partition_removed_asks_only_its_level(self, tmp_path: Path) -> None:
        prepare = _edit_hardware("P_Homogeneous", trust="trusted")
        assert fixture_verdict_rows(tmp_path, remove_file("hardware/P_Homogeneous.yaml"), prepare=prepare) == (
            ("lower_allocation", "P_Homogeneous", "asil", "D", None),
        )

    def test_a_trusted_partition_removed_and_a_confined_one_created_under_another_name_is_not_asked(
        self, tmp_path: Path
    ) -> None:
        """The removal gap in its remove-and-recreate shape: no trust question.

        A changed partition under a new name is no rename: a removal plus a
        confined creation, neither asking on trust (under one name the edit asks
        ``declare_partition_protection``). Families 7 and 8 still ask the
        withdrawn level and argument.
        """
        prepare = _edit_hardware("P_Argued", trust="trusted")

        def edit(model_root: Path) -> None:
            document = read_yaml(model_root / "hardware" / "P_Argued.yaml")
            (model_root / "hardware" / "P_Argued.yaml").unlink()
            renamed = {key: value for key, value in document.items() if key not in ("asil", "coexistence")}
            write_yaml(
                model_root / "hardware" / "P_Renamed.yaml",
                {**renamed, "name": "P_Renamed", "trust": "trusted_with_protection"},
            )
            _repoint_task("Task_Argued", "P_Renamed")(model_root)

        assert fixture_verdict_rows(tmp_path, edit, prepare=prepare) == (
            ("lower_allocation", "P_Argued", "asil", "D", None),
            ("lower_allocation", "P_Argued", "coexistence", PARTITION_ARGUED_TEXT, None),
        )

    def test_a_trusted_partition_renamed_keeping_its_class_asks_nothing(self, tmp_path: Path) -> None:
        """A content-identical ``remove`` + ``create`` is one owner under two names, its class included."""
        prepare = _edit_hardware("P_Argued", trust="trusted")

        def edit(model_root: Path) -> None:
            document = read_yaml(model_root / "hardware" / "P_Argued.yaml")
            (model_root / "hardware" / "P_Argued.yaml").unlink()
            write_yaml(model_root / "hardware" / "P_Renamed.yaml", {**document, "name": "P_Renamed"})
            _repoint_task("Task_Argued", "P_Renamed")(model_root)

        assert fixture_verdict_rows(tmp_path, edit, prepare=prepare) == ()

    def test_a_partition_renamed_and_made_trusted_asks_the_grant_after_every_other_partition_line(
        self, tmp_path: Path
    ) -> None:
        """Not a rename — the content differs — so ``P_Argued`` is removed whole and ``P_Renamed`` created.

        The withdrawn level and argument and the declared argument are families 7
        and 8; the grant is family 9 and renders after them, in ``_decide``'s order.
        """

        def edit(model_root: Path) -> None:
            document = read_yaml(model_root / "hardware" / "P_Argued.yaml")
            (model_root / "hardware" / "P_Argued.yaml").unlink()
            write_yaml(
                model_root / "hardware" / "P_Renamed.yaml", {**document, "name": "P_Renamed", "trust": "trusted"}
            )
            _repoint_task("Task_Argued", "P_Renamed")(model_root)

        assert fixture_verdict_rows(tmp_path, edit) == (
            ("lower_allocation", "P_Argued", "asil", "D", None),
            ("lower_allocation", "P_Argued", "coexistence", PARTITION_ARGUED_TEXT, None),
            ("declare_partition_coexistence", "P_Renamed", "coexistence", "", PARTITION_ARGUED_TEXT),
            ("grant_partition_trust", "P_Renamed", "trust", "non_trusted", "trusted"),
        )

    def test_the_trust_line_follows_the_partition_s_level_line(self, tmp_path: Path) -> None:
        """One partition lowered and made ``trusted`` in one edit: family 7's line, then family 9's."""
        assert fixture_verdict_rows(tmp_path, _edit_hardware("P_Homogeneous", asil="B", trust="trusted")) == (
            ("lower_allocation", "P_Homogeneous", "asil", "D", "B"),
            ("grant_partition_trust", "P_Homogeneous", "trust", "non_trusted", "trusted"),
        )

    def test_the_owner_family_table_names_the_trust_family_for_a_hardware_rename(self) -> None:
        from swcraft_tools.editing.safety_guard import _AMBIGUITY_OWNER_FAMILIES

        assert "partition-trust" in _AMBIGUITY_OWNER_FAMILIES[("element", "hardware")]

    @staticmethod
    def _twin_trusted_partitions(model_root: Path) -> None:
        for name in ("T_A", "T_B"):
            _new_partition(name, trust="trusted", description="An identical trusted twin.")(model_root)

    @staticmethod
    def _crosswise_twins(model_root: Path) -> None:
        for name in ("T_A", "T_B"):
            (model_root / "hardware" / f"{name}.yaml").unlink()
        for name in ("T_C", "T_D"):
            _new_partition(name, trust="trusted", description="An identical trusted twin.")(model_root)

    def test_an_ambiguous_rename_pairing_on_trusted_partitions_asks_with_the_note(self, tmp_path: Path) -> None:
        """Two identical ``trusted`` partitions out, two in: no rename, each creation a grant, and the note.

        The ambiguity bears on the owners through the ``partition-trust`` row of
        ``_AMBIGUITY_OWNER_FAMILIES``.
        """
        delta, baseline, staged = outcome_delta(
            tmp_path, SAFETY_MODEL_ROOT, self._crosswise_twins, prepare=self._twin_trusted_partitions
        )
        verdict = safety_verdict(delta, baseline, staged=staged)

        assert [(change.kind.value, change.resource) for change in verdict.changes] == [
            ("grant_partition_trust", "T_C"),
            ("grant_partition_trust", "T_D"),
        ]
        assert len(verdict.notes) == 1, verdict.notes
        assert "layer 'hardware'" in verdict.notes[0]
        assert "T_A, T_B were removed and T_C, T_D created" in verdict.notes[0]

    def test_a_unique_rename_pairing_on_a_trusted_partition_asks_nothing(self, tmp_path: Path) -> None:
        """The contrast: one twin out, one in, so the pairing is unique and the class travels with the name."""

        def edit(model_root: Path) -> None:
            (model_root / "hardware" / "T_A.yaml").unlink()
            _new_partition("T_C", trust="trusted", description="An identical trusted twin.")(model_root)

        delta, baseline, staged = outcome_delta(
            tmp_path, SAFETY_MODEL_ROOT, edit, prepare=self._twin_trusted_partitions
        )
        verdict = safety_verdict(delta, baseline, staged=staged)

        assert verdict.changes == ()
        assert verdict.notes == ()

    @staticmethod
    def _reading_of(snapshot: ModelSnapshot) -> SafetyReading:
        """*snapshot*'s :class:`SafetyReading`, every layer the reader reads passed in."""
        return safety_reading(
            snapshot.swcs,
            snapshot.interfaces,
            snapshot.tasks,
            snapshot.requirements,
            tuple(snapshot.hardware),
            snapshot.compositions,
        )

    def test_the_reading_holds_the_declared_class_off_the_default_only(self, tmp_path: Path) -> None:
        """``SafetyReading.partition_trust``: first wins, ``non_trusted`` absent, every other class present."""

        def prepare(model_root: Path) -> None:
            _edit_hardware("P_Homogeneous", trust="trusted")(model_root)
            _edit_hardware("P_Argued", trust="trusted_with_protection")(model_root)
            _edit_hardware("P_Mixed", trust="non_trusted")(model_root)

        _, baseline, _ = outcome_delta(
            tmp_path, SAFETY_MODEL_ROOT, _edit_hardware("CORE0", threshold=0.9), prepare=prepare
        )
        reading = self._reading_of(baseline)

        assert dict(reading.partition_trust) == {"P_Argued": "trusted_with_protection", "P_Homogeneous": "trusted"}

    def test_the_reading_s_first_file_of_a_name_wins(self, tmp_path: Path) -> None:
        """Two files of one partition name: the first in reader order is the class read, ``trusted`` here.

        The second, ``non_trusted``, is ``hardware.duplicate-name``'s; were the
        last to win, the reading would drop the partition as the default class.
        """

        def prepare(model_root: Path) -> None:
            for file_name, trust in (("a_first", "trusted"), ("b_second", "non_trusted")):
                document = {"name": "P_Dup", "kind": "partition", "core": "CORE0", "asil": "D", "trust": trust}
                write_yaml(model_root / "hardware" / f"{file_name}.yaml", document)

        # A snapshot and no delta: the differ refuses two elements of one key.
        root = tmp_path / "model"
        shutil.copytree(SAFETY_MODEL_ROOT, root)
        prepare(root)
        baseline = load_snapshot(str(root))
        reading = self._reading_of(baseline)

        assert reading.partition_trust.get("P_Dup") == "trusted"

    def test_an_illegal_grant_is_refused_by_pass_d_and_never_asked(self, tmp_path: Path) -> None:
        """A grant below the processor's highest level is refused by pass D and never asked.

        It is ``safety.trusted-partition-below-processor-level`` in the staged result.
        """

        def prepare(model_root: Path) -> None:
            _edit_hardware("PARTITION0", asil="D")(model_root)
            _new_partition("P_Low", asil="B")(model_root)

        project = clean_project(tmp_path, prepare)
        operation = {
            "operation": "update",
            "address": {"layer": "hardware", "element": "P_Low", "path": [{"field": "trust"}]},
            "value": "trusted",
        }
        response, questions, _ = through_the_engine(project, [operation])

        assert response["error"] == "consistency-violation", response
        assert response["message"].startswith(
            "Partition 'P_Low' (trusted, ASIL B) shares the processor with partition 'PARTITION0' (ASIL D)"
        )
        assert "additional" not in response, response
        assert questions == []
        assert "trust" not in read_yaml(project / "model" / "hardware" / "P_Low.yaml")

    def test_a_project_that_declares_no_trust_is_asked_nothing_about_it(self, tmp_path: Path) -> None:
        """``examples/basic``: one partition, ``non_trusted`` by default; confining it further asks nothing."""
        delta, baseline, staged = delta_over(
            tmp_path, EXAMPLES_BASIC_MODEL, _edit_hardware("PARTITION0", trust="trusted_with_protection")
        )
        assert safety_verdict(delta, baseline, staged=staged).changes == ()


# The guard reads an `instance` entry as the type it resolves to, as the same entry
# written with `swc`


def _argued_task_written_with_instances(root: Path) -> None:
    """``Task_Argued``'s two entries rewritten to ``instance``; each component is the root member of its name."""
    path = root / "tasks" / "Task_Argued.yaml"
    document = read_yaml(path)
    document["runnables"] = [
        {"instance": entry["swc"], "runnable": entry["runnable"]} for entry in document["runnables"]
    ]
    write_yaml(path, document)


def _join_task_by_instance(task: str, member: str, runnable: str) -> Callable[[Path], None]:
    """Schedule one more runnable in one task, naming the occurrence by ``instance``."""

    def edit(root: Path) -> None:
        path = root / "tasks" / f"{task}.yaml"
        document = read_yaml(path)
        document["runnables"].append({"instance": member, "runnable": runnable})
        write_yaml(path, document)

    return edit


class TestTheGuardReadsTheResolvedType:
    def test_a_QM_component_joining_an_ARGUED_task_by_instance_asks_as_by_swc(self, tmp_path: Path) -> None:
        """``test_a_QM_component_joining_an_ARGUED_task_asks``, the entry written with ``instance``."""
        by_instance = fixture_verdict_rows(
            tmp_path / "instance", _join_task_by_instance("Task_Homogeneous", "DiagnosticsAgent", "Diagnose")
        )
        by_swc = fixture_verdict_rows(tmp_path / "swc", join_task("Task_Homogeneous", "DiagnosticsAgent", "Diagnose"))
        assert by_instance == by_swc
        assert [row[:3] for row in by_instance] == [("declare_coexistence", "Task_Homogeneous", "coexistence")]

    def test_removing_an_argued_task_whose_span_comes_through_instance_entries_is_a_withdrawal(
        self, tmp_path: Path
    ) -> None:
        """``_levels_spanned`` reads ``instance`` itself and resolves it over the baseline's compositions."""
        delta, baseline, staged = outcome_delta(
            tmp_path,
            SAFETY_MODEL_ROOT,
            lambda root: (root / "tasks" / "Task_Argued.yaml").unlink(),
            prepare=_argued_task_written_with_instances,
        )
        assert any(entry.get("instance") for entry in baseline_task_runnables(baseline, "Task_Argued"))
        (change,) = safety_verdict(delta, baseline, staged=staged).changes
        assert (change.kind, change.resource, change.field) == (
            legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION,
            "Task_Argued",
            "coexistence",
        )


def baseline_task_runnables(snapshot: ModelSnapshot, task: str) -> list[dict[str, Any]]:
    """One task's runnable entries as the snapshot dumps them."""
    (held,) = [candidate for candidate in snapshot.tasks if candidate.name == task]
    return [entry.model_dump() for entry in held.runnables]


# The rows a `confirm_links` update adds, under the two gates


class TestConfirmedLinksAreJudgedByBothGates:
    """The server's link rows are the delta's like the client's: an approved scope must cover them.

    On ``update-requirement-version-confirming-links``'s seed: ``REQ_EXAMPLE_001`` raised to version 2 confirms
    four component links (two own, one port's bare id) and the interface's ``@1``.
    """

    VECTOR = "update-requirement-version-confirming-links"
    VERSION = {"layer": "requirements", "element": "REQ_EXAMPLE_001", "path": [{"field": "version"}]}

    @pytest.fixture
    def seeded(self, tmp_path: Path) -> Path:
        return fixtures.build_fixture(tmp_path / "project", self.VECTOR)

    def _ask(self, project: Path, scope: list[dict[str, Any]] | None) -> dict[str, Any]:
        from swcraft_tools.editing.engine import HostChannel, handle_request

        token = handle_request({"operation": "discover", "form": "baseline"}, project=project)["baseline"]
        return handle_request(
            {
                "operation": "change_set",
                "baseline": token,
                "operations": [{"operation": "update", "address": self.VERSION, "value": 2, "confirm_links": True}],
            },
            project=project,
            host=HostChannel(approved_scope=scope),
        )

    def test_a_scope_covering_the_update_alone_refuses_the_servers_rows(self, seeded: Path) -> None:
        answer = self._ask(seeded, [{"operation": "update", "address": self.VERSION}])
        assert answer["error"] == UNAUTHORIZED_DELTA
        named = {(address["layer"], address["element"]) for address in answer["addresses"]}
        assert named == {("swc", "ExampleSWC"), ("swc", "ExampleConsumerSWC"), ("interfaces", "IExample")}

    def test_a_scope_covering_every_row_admits_the_set(self, seeded: Path) -> None:
        scope = [{"operation": "update", "address": self.VERSION}] + [
            {"operation": operation, "address": {"layer": layer}}
            for operation in ("remove", "create")
            for layer in ("swc", "interfaces")
        ]
        answer = self._ask(seeded, scope)
        assert answer["status"] == "staged", answer
        assert {entry.get("origin") for entry in answer["delta"]} == {None, "server"}

    def test_a_client_operation_outside_the_scope_is_refused_before_the_model_is_read(
        self, seeded: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import swcraft_tools.editing.engine as engine

        def load(model_root: str) -> Any:
            raise AssertionError("the model was read before gate 1 refused the client's own operation")

        token = engine.handle_request({"operation": "discover", "form": "baseline"}, project=seeded)["baseline"]
        monkeypatch.setattr(engine, "load_snapshot", load)
        answer = engine.handle_request(
            {
                "operation": "change_set",
                "baseline": token,
                "operations": [{"operation": "update", "address": self.VERSION, "value": 2, "confirm_links": True}],
            },
            project=seeded,
            host=engine.HostChannel(approved_scope=[]),
        )
        assert answer["error"] == UNAUTHORIZED_DELTA


class TestStagingPairsWhatTheGuardPairs:
    """The guard's whole-element renames are staging's, case by case.

    :func:`_detect_renames` and staging's ``_rename_pairs`` call one function
    (``editing/renames.py``); these cases hold that both are handed the same
    values.
    """

    @staticmethod
    def _renamed_requirement(root: Path) -> None:
        held = read_yaml(root / "requirements" / "REQ-SAFETY-002.yaml")
        held["id"] = "REQ-SAFETY-020"
        write_yaml(root / "requirements" / "REQ-SAFETY-020.yaml", held)
        (root / "requirements" / "REQ-SAFETY-002.yaml").unlink()
        for bearer in ("SpeedSensor", "PlainWorker"):
            satisfies_at(
                bearer, None, lambda links: ["REQ-SAFETY-020@1" if link == SPEED_LINK else link for link in links]
            )(root)

    @staticmethod
    def _renamed_and_lowered(root: Path) -> None:
        rename_component("TorqueLimiter", "TL2")(root)
        document = read_yaml(root / "swc" / "safety" / "TL2.yaml")
        document["asil"] = "QM"
        write_yaml(root / "swc" / "safety" / "TL2.yaml", document)

    @pytest.mark.parametrize(
        ("case", "expected"),
        [
            ("TorqueLimiter", {("swc", "TorqueLimiter"): "TL2"}),
            ("PlainWorker", {("swc", "PlainWorker"): "PW2"}),
            ("SpeedSensor", {("swc", "SpeedSensor"): "SS2"}),
            ("requirement", {("requirements", "REQ-SAFETY-002"): "REQ-SAFETY-020"}),
            ("renamed-and-lowered", {}),
        ],
    )
    def test_over_an_edited_model(self, case: str, expected: dict[tuple[str, str], str], tmp_path: Path) -> None:
        edits: dict[str, Callable[[Path], None]] = {
            "TorqueLimiter": rename_component("TorqueLimiter", "TL2"),
            "PlainWorker": rename_component("PlainWorker", "PW2"),
            "SpeedSensor": rename_component("SpeedSensor", "SS2"),
            "requirement": self._renamed_requirement,
            "renamed-and-lowered": self._renamed_and_lowered,
        }
        from swcraft_tools.editing.safety_guard import _detect_renames

        delta, _baseline, _staged = outcome_delta(tmp_path, SAFETY_MODEL_ROOT, edits[case])

        guarded = guarded_element_renames(_detect_renames(delta))

        assert guarded == expected
        assert staged_renames_of(delta) == guarded

    def test_through_the_engine_on_the_one_exemption(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        staged, guarded = spy_on_the_two_pairings(monkeypatch)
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

        assert committed_with(tmp_path, renamed) == ("committed", [])
        assert staged == [{("swc", "Aux1"): "AuxRenamed"}]
        assert guarded and all(decided == staged[0] for decided in guarded)

    def test_through_the_engine_on_the_crosswise_twins(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        staged, guarded = spy_on_the_two_pairings(monkeypatch)

        status, _shown = committed_with(tmp_path, crosswise_rename_pairs(), twin_rename_pairs)

        assert status == "committed"
        assert staged == [{}]
        assert guarded and all(decided == {} for decided in guarded)
