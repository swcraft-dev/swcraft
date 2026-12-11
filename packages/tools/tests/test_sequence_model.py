"""Tests for the Sequence model (schema, reader, writer, validator)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from engine_model import (
    commit,
    commit_on_scaffold,
    complete_component,
    create,
    partition_operations,
    project_for,
    root_member,
)
from engine_refusal import fields_named, refused
from model_files import rewrite_element
from pydantic import ValidationError
from swcraft_tools.reader import find_element_file, read_sequences
from swcraft_tools.schema import Sequence, SequenceStep
from swcraft_tools.validator import check_sequence_consistency


def _write_yaml(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, default_flow_style=False, sort_keys=False), encoding="utf-8")


VALID_SEQUENCE = {
    "name": "task10ms_speed_cycle",
    "task": "Task_10ms",
    "title": "Speed control cycle",
    "steps": [
        {"swc": "SpeedCtrlSWC", "runnable": "SpeedCtrl_Run"},
        {
            "swc": "SpeedCtrlSWC",
            "runnable": "TorqueCalc_Run",
            "note": "uses filtered speed from the previous step",
        },
    ],
}


# ---------------------------------------------------------------------------
# SequenceStep
# ---------------------------------------------------------------------------


def test_sequence_step_valid():
    step = SequenceStep(swc="SpeedCtrlSWC", runnable="SpeedCtrl_Run")
    assert step.swc == "SpeedCtrlSWC"
    assert step.runnable == "SpeedCtrl_Run"
    assert step.note == ""


def test_sequence_step_note_optional_default_empty():
    step = SequenceStep(swc="SpeedCtrlSWC", runnable="SpeedCtrl_Run")
    assert step.note == ""


def test_sequence_step_note_set():
    step = SequenceStep(swc="SpeedCtrlSWC", runnable="TorqueCalc_Run", note="uses filtered speed")
    assert step.note == "uses filtered speed"


def test_sequence_step_empty_swc_raises():
    with pytest.raises(ValidationError):
        SequenceStep(swc="", runnable="SpeedCtrl_Run")


def test_sequence_step_empty_runnable_raises():
    with pytest.raises(ValidationError):
        SequenceStep(swc="SpeedCtrlSWC", runnable="")


def test_sequence_step_whitespace_swc_raises():
    with pytest.raises(ValidationError):
        SequenceStep(swc="   ", runnable="SpeedCtrl_Run")


def test_sequence_step_whitespace_runnable_raises():
    with pytest.raises(ValidationError):
        SequenceStep(swc="SpeedCtrlSWC", runnable="   ")


class TestTheSelector:
    """A step names its component by exactly one of ``swc`` and ``instance``."""

    def test_both_selectors_are_refused(self) -> None:
        with pytest.raises(ValidationError, match="exactly one of 'swc' and 'instance'"):
            SequenceStep(swc="A", instance="a", runnable="Run")

    def test_neither_selector_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="exactly one of 'swc' and 'instance'"):
            SequenceStep(runnable="Run")

    def test_an_explicit_null_swc_is_the_exactly_one_refusal(self) -> None:
        with pytest.raises(ValidationError, match="exactly one of 'swc' and 'instance'"):
            SequenceStep.model_validate({"swc": None, "runnable": "Run"})

    def test_instance_alone_is_accepted(self) -> None:
        step = SequenceStep(instance="left/worker", runnable="Run")
        assert (step.swc, step.instance) == (None, "left/worker")

    @pytest.mark.parametrize("blank", ["", "   "])
    def test_a_blank_instance_is_refused(self, blank: str) -> None:
        with pytest.raises(ValidationError, match="must not be empty"):
            SequenceStep(instance=blank, runnable="Run")

    def test_the_triple_written_twice_is_refused(self) -> None:
        step = {"instance": "left/worker", "runnable": "Run"}
        with pytest.raises(ValidationError, match="duplicate"):
            Sequence(name="s", task="T", steps=[step, step])

    def test_the_same_runnable_through_two_selectors_loads(self) -> None:
        sequence = Sequence(
            name="s", task="T", steps=[{"swc": "A", "runnable": "Run"}, {"instance": "A", "runnable": "Run"}]
        )
        assert len(sequence.steps) == 2


# ---------------------------------------------------------------------------
# Sequence
# ---------------------------------------------------------------------------


def test_sequence_valid():
    seq = Sequence(**VALID_SEQUENCE)
    assert seq.name == "task10ms_speed_cycle"
    assert seq.task == "Task_10ms"
    assert seq.title == "Speed control cycle"
    assert len(seq.steps) == 2
    assert seq.steps[0].swc == "SpeedCtrlSWC"
    assert seq.steps[0].runnable == "SpeedCtrl_Run"
    assert seq.steps[0].note == ""
    assert seq.steps[1].note == "uses filtered speed from the previous step"


def test_sequence_title_defaults_empty():
    data = {**VALID_SEQUENCE, "title": None}
    del data["title"]
    seq = Sequence(**data)
    assert seq.title == ""


def test_sequence_empty_name_raises():
    data = {**VALID_SEQUENCE, "name": ""}
    with pytest.raises(ValidationError):
        Sequence(**data)


def test_sequence_whitespace_name_raises():
    data = {**VALID_SEQUENCE, "name": "   "}
    with pytest.raises(ValidationError):
        Sequence(**data)


def test_sequence_empty_task_raises():
    data = {**VALID_SEQUENCE, "task": ""}
    with pytest.raises(ValidationError):
        Sequence(**data)


def test_sequence_whitespace_task_raises():
    data = {**VALID_SEQUENCE, "task": "   "}
    with pytest.raises(ValidationError):
        Sequence(**data)


def test_sequence_empty_steps_list_raises():
    data = {**VALID_SEQUENCE, "steps": []}
    with pytest.raises(ValidationError):
        Sequence(**data)


def test_sequence_duplicate_step_pair_raises():
    step = {"swc": "SpeedCtrlSWC", "runnable": "SpeedCtrl_Run"}
    data = {**VALID_SEQUENCE, "steps": [step, dict(step)]}
    with pytest.raises(ValidationError):
        Sequence(**data)


@pytest.mark.parametrize(
    "bad_name",
    [
        "has space",
        "has-hyphen",
        "1leading_digit",
        "trailing/slash",
        "with.dot",
    ],
)
def test_sequence_non_identifier_name_raises(bad_name):
    data = {**VALID_SEQUENCE, "name": bad_name}
    with pytest.raises(ValidationError):
        Sequence(**data)


@pytest.mark.parametrize(
    "good_name",
    ["task10ms_speed_cycle", "_leading_underscore", "CamelCase", "a", "a1b2c3"],
)
def test_sequence_identifier_shaped_name_passes(good_name):
    data = {**VALID_SEQUENCE, "name": good_name}
    seq = Sequence(**data)
    assert seq.name == good_name


# ---------------------------------------------------------------------------
# read_sequences
# ---------------------------------------------------------------------------


class TestReadSequences:
    def test_reads_all_sequence_yaml_under_sequences_dir(self, tmp_path):
        _write_yaml(tmp_path / "sequences" / "task10ms_speed_cycle.yaml", VALID_SEQUENCE)
        other = {
            **VALID_SEQUENCE,
            "name": "task10ms_other_cycle",
            "steps": [{"swc": "SpeedCtrlSWC", "runnable": "SpeedCtrl_Run"}],
        }
        _write_yaml(tmp_path / "sequences" / "task10ms_other_cycle.yaml", other)
        sequences = read_sequences(str(tmp_path))
        assert len(sequences) == 2
        names = {s.name for s in sequences}
        assert names == {"task10ms_speed_cycle", "task10ms_other_cycle"}

    def test_missing_sequences_dir_returns_empty_list(self, tmp_path):
        sequences = read_sequences(str(tmp_path))
        assert sequences == []

    def test_invalid_sequence_yaml_raises_with_offending_filename(self, tmp_path):
        invalid = {"name": "", "task": "Task_10ms", "steps": []}
        bad_path = tmp_path / "sequences" / "Bad.yaml"
        _write_yaml(bad_path, invalid)
        with pytest.raises(ValueError, match="Bad.yaml"):
            read_sequences(str(tmp_path))

    def test_malformed_yaml_syntax_raises_with_offending_filename(self, tmp_path):
        # Syntactically-broken YAML (unclosed bracket) — a yaml.YAMLError, not
        # a pydantic ValidationError, must still surface the filename.
        broken_path = tmp_path / "sequences" / "Broken.yaml"
        broken_path.parent.mkdir(parents=True, exist_ok=True)
        broken_path.write_text("name: task10ms_speed_cycle\nsteps: [swc: Foo, runnable: Bar\n", encoding="utf-8")
        with pytest.raises(ValueError, match="Broken.yaml"):
            read_sequences(str(tmp_path))


# ---------------------------------------------------------------------------
# find_element_file over sequences
# ---------------------------------------------------------------------------


class TestFindElementFileSequences:
    def test_finds_existing_sequence_returns_path(self, tmp_path):
        _write_yaml(tmp_path / "sequences" / "task10ms_speed_cycle.yaml", VALID_SEQUENCE)
        result = find_element_file(str(tmp_path), "sequences", "task10ms_speed_cycle")
        assert result is not None
        assert "task10ms_speed_cycle.yaml" in result

    def test_nonexistent_sequence_returns_none(self, tmp_path):
        (tmp_path / "sequences").mkdir()
        result = find_element_file(str(tmp_path), "sequences", "missing")
        assert result is None

    def test_missing_sequences_dir_returns_none(self, tmp_path):
        result = find_element_file(str(tmp_path), "sequences", "missing")
        assert result is None


# ---------------------------------------------------------------------------
# A sequence created through the editing engine
# ---------------------------------------------------------------------------

#: The task ``Task_10ms`` maps these, in this order.
_MAPPED = (("SpeedCtrlSWC", "SpeedCtrl_Run"), ("SpeedCtrlSWC", "TorqueCalc_Run"), ("BrakeSWC", "Brake_Run"))


def _step(swc: str, runnable: str, **fields: str) -> dict[str, str]:
    return {"swc": swc, "runnable": runnable, **fields}


def _created_sequence(name: str, *steps: dict[str, str], task: str = "Task_10ms", **fields: str) -> dict[str, Any]:
    return create("sequences", name, {"name": name, "task": task, "steps": list(steps), **fields})


@pytest.fixture
def sequence_project(tmp_path: Path) -> Path:
    """``Task_10ms`` mapping :data:`_MAPPED` in order, and ``OtherSWC.OtherRun`` mapped nowhere."""
    runnables: dict[str, list[dict[str, Any]]] = {"OtherSWC": [{"name": "OtherRun", "events": []}]}
    for swc, runnable in _MAPPED:
        runnables.setdefault(swc, []).append({"name": runnable, "events": []})
    components = [
        create("swc", swc, complete_component({"name": swc, "group": "body", "runnables": listed}))
        for swc, listed in runnables.items()
    ]
    task = {
        "name": "Task_10ms",
        "period": 0.01,
        "priority": 5,
        "partition": "PARTITION0",
        "runnables": [{"swc": swc, "runnable": runnable} for swc, runnable in _MAPPED],
    }
    commit_on_scaffold(
        tmp_path / "model",
        *partition_operations("PARTITION0"),
        *components,
        *map(root_member, runnables),
        create("tasks", "Task_10ms", task),
    )
    return tmp_path


class TestCreatingASequence:
    """A sequence created through the engine, and what pass B, C and D refuse of it."""

    def test_a_sequence_is_stored_in_its_layer_and_reads_back(self, sequence_project: Path) -> None:
        note = "uses filtered speed from the previous step"
        commit(
            sequence_project,
            _created_sequence(
                "task10ms_speed_cycle",
                _step(*_MAPPED[0]),
                _step(*_MAPPED[1], note=note),
                title="Speed control cycle",
            ),
        )

        assert (sequence_project / "model" / "sequences" / "task10ms_speed_cycle.yaml").is_file()
        (sequence,) = read_sequences(str(sequence_project / "model"))
        assert (sequence.name, sequence.task, sequence.title) == (
            "task10ms_speed_cycle",
            "Task_10ms",
            "Speed control cycle",
        )
        assert [step.note for step in sequence.steps] == ["", note]

    @pytest.mark.parametrize(
        "steps",
        [
            pytest.param(_MAPPED[:2], id="the-task-s-entries-in-order"),
            pytest.param(_MAPPED[::2], id="an-ordered-subset"),
        ],
    )
    def test_steps_in_the_task_s_order_are_committed(
        self, sequence_project: Path, steps: tuple[tuple[str, str], ...]
    ) -> None:
        commit(sequence_project, _created_sequence("cycle", *(_step(*step) for step in steps)))

        (sequence,) = read_sequences(str(sequence_project / "model"))
        assert [(step.swc, step.runnable) for step in sequence.steps] == list(steps)

    def test_a_name_the_layer_holds_is_refused(self, sequence_project: Path) -> None:
        commit(sequence_project, _created_sequence("cycle", _step(*_MAPPED[0])))

        response = refused(sequence_project, _created_sequence("cycle", _step(*_MAPPED[0])))

        assert response["error"] == "identity-conflict"
        assert response["addresses"] == [{"layer": "sequences", "element": "cycle"}]

    @pytest.mark.parametrize("name", ["a/b", "a\\b", "..", "../evil"])
    def test_a_name_that_is_no_single_path_segment_is_refused(self, sequence_project: Path, name: str) -> None:
        assert refused(sequence_project, _created_sequence(name, _step(*_MAPPED[0])))["error"] == "schema-violation"

    def test_an_absent_task_is_a_broken_reference_at_the_task(self, sequence_project: Path) -> None:
        response = refused(sequence_project, _created_sequence("cycle", _step(*_MAPPED[0]), task="Missing"))

        assert response["error"] == "broken-reference"
        assert fields_named(response) == ["task"]
        assert "Missing" in response["message"]

    def test_a_step_the_task_does_not_map_is_a_broken_reference_at_the_step(self, sequence_project: Path) -> None:
        response = refused(sequence_project, _created_sequence("cycle", _step("OtherSWC", "OtherRun")))

        assert response["error"] == "broken-reference"
        assert fields_named(response) == ["steps"]
        assert "OtherSWC" in response["message"]

    def test_steps_out_of_the_task_s_order_are_refused(self, sequence_project: Path) -> None:
        response = refused(sequence_project, _created_sequence("cycle", _step(*_MAPPED[1]), _step(*_MAPPED[0])))

        assert response["error"] == "consistency-violation"
        assert fields_named(response) == ["steps"]
        assert "order" in response["message"]

    def test_a_repeated_step_is_refused(self, sequence_project: Path) -> None:
        response = refused(sequence_project, _created_sequence("cycle", _step(*_MAPPED[0]), _step(*_MAPPED[0])))

        assert response["error"] == "schema-violation"
        assert response["addresses"] == [{"layer": "sequences", "element": "cycle"}]

    @pytest.mark.parametrize(
        ("swc", "runnable", "field"),
        [
            pytest.param("GhostSWC", "GhostRun", "swc", id="unknown-component"),
            pytest.param("SpeedCtrlSWC", "GhostRun", "runnable", id="unknown-runnable"),
        ],
    )
    def test_a_step_over_a_stale_task_entry_is_refused_at_the_entry(
        self, sequence_project: Path, swc: str, runnable: str, field: str
    ) -> None:
        """A task entry hand-edited to name nothing is resolved against the model, not trusted for its membership."""
        rewrite_element(
            sequence_project / "model",
            "tasks",
            "Task_10ms",
            lambda document: document.update(runnables=[{"swc": swc, "runnable": runnable}]),
        )

        response = refused(sequence_project, _created_sequence("cycle", _step(swc, runnable)))

        assert response["error"] == "broken-reference"
        (address,) = response["addresses"]
        assert address["element"] == "Task_10ms"
        assert address["path"][-1] == {"field": field}
        assert (swc if field == "swc" else runnable) in response["message"]


# ---------------------------------------------------------------------------
# check_sequence_consistency
# ---------------------------------------------------------------------------


def _component(name: str, *runnables: str) -> dict[str, Any]:
    """Return the ``create`` of the completed ``body`` component *name* holding *runnables*, none with an event."""
    value = {
        "name": name,
        "group": "body",
        "type": "application",
        "ports": [],
        "runnables": [{"name": runnable, "events": []} for runnable in runnables],
    }
    return create("swc", name, complete_component(value))


def _sequence(name: str, steps: list[dict[str, str]]) -> dict[str, Any]:
    return create("sequences", name, {"name": name, "task": "Task_10ms", "steps": steps})


def _committed_task(tmp_path: Path, *operations: dict[str, Any], mappings: list[tuple[str, str]] | None = None) -> Path:
    """Commit the components and ``Task_10ms`` mapping their runnables in *mappings*' order, then *operations*.

    *mappings* is a list of ``(swc, runnable)``. The task runs in ``PARTITION0``; the scaffold and the partition
    lead the one change set. Return the model root.
    """
    mappings = mappings or [
        ("SpeedCtrlSWC", "SpeedCtrl_Run"),
        ("SpeedCtrlSWC", "TorqueCalc_Run"),
    ]
    runnables: dict[str, list[str]] = {}
    for swc, runnable in mappings:
        runnables.setdefault(swc, []).append(runnable)
    task = {"name": "Task_10ms", "period": 0.01, "priority": 5, "partition": "PARTITION0"}
    task["runnables"] = [{"swc": swc, "runnable": runnable} for swc, runnable in mappings]
    return commit_on_scaffold(
        tmp_path / "model",
        *partition_operations("PARTITION0"),
        *(_component(swc, *names) for swc, names in runnables.items()),
        create("tasks", "Task_10ms", task),
        *operations,
    )


class TestCheckSequenceConsistency:
    def test_no_sequences_dir_is_consistent(self, tmp_path):
        model = _committed_task(tmp_path)
        result = check_sequence_consistency(str(model))
        assert result.consistent is True
        assert result.issues == []

    def test_valid_sequence_is_consistent(self, tmp_path):
        model = _committed_task(
            tmp_path,
            _sequence(
                "task10ms_speed_cycle",
                [
                    {"swc": "SpeedCtrlSWC", "runnable": "SpeedCtrl_Run"},
                    {"swc": "SpeedCtrlSWC", "runnable": "TorqueCalc_Run"},
                ],
            ),
        )
        result = check_sequence_consistency(str(model))
        assert result.consistent is True
        assert result.issues == []

    def test_valid_ordered_subset_is_consistent(self, tmp_path):
        model = _committed_task(
            tmp_path,
            _sequence(
                "task10ms_speed_cycle",
                [
                    {"swc": "SpeedCtrlSWC", "runnable": "SpeedCtrl_Run"},
                    {"swc": "BrakeSWC", "runnable": "Brake_Run"},
                ],
            ),
            mappings=[
                ("SpeedCtrlSWC", "SpeedCtrl_Run"),
                ("SpeedCtrlSWC", "TorqueCalc_Run"),
                ("BrakeSWC", "Brake_Run"),
            ],
        )
        result = check_sequence_consistency(str(model))
        assert result.consistent is True
        assert result.issues == []

    def test_duplicate_sequence_name_across_files_raises(self, tmp_path):
        model = _committed_task(
            tmp_path, _sequence("task10ms_speed_cycle", [{"swc": "SpeedCtrlSWC", "runnable": "SpeedCtrl_Run"}])
        )
        # Hand-write a second file declaring the same sequence name: the engine refuses the duplicate.
        _write_yaml(
            model / "sequences" / "task10ms_speed_cycle_dup.yaml",
            {
                "name": "task10ms_speed_cycle",
                "task": "Task_10ms",
                "steps": [{"swc": "SpeedCtrlSWC", "runnable": "SpeedCtrl_Run"}],
            },
        )
        result = check_sequence_consistency(str(model))
        assert result.consistent is False
        assert any("task10ms_speed_cycle" in issue for issue in result.issues)

    def test_unknown_task_reference_raises(self, tmp_path):
        model = _committed_task(tmp_path)
        _write_yaml(
            model / "sequences" / "orphan.yaml",
            {
                "name": "orphan",
                "task": "GhostTask",
                "steps": [{"swc": "SpeedCtrlSWC", "runnable": "SpeedCtrl_Run"}],
            },
        )
        result = check_sequence_consistency(str(model))
        assert result.consistent is False
        assert any("GhostTask" in issue for issue in result.issues)

    def test_step_not_mapped_to_task_raises(self, tmp_path):
        model = _committed_task(tmp_path, _component("OtherSWC", "OtherRun"))
        _write_yaml(
            model / "sequences" / "bad_step.yaml",
            {
                "name": "bad_step",
                "task": "Task_10ms",
                "steps": [{"swc": "OtherSWC", "runnable": "OtherRun"}],
            },
        )
        result = check_sequence_consistency(str(model))
        assert result.consistent is False
        assert any("OtherSWC" in issue for issue in result.issues)

    def test_stale_task_mapping_unknown_swc_raises(self, tmp_path):
        """check_sequence_consistency resolves the SWC of a task entry against the real model.

        A hand-edited task.yaml lists {swc, runnable} whose SWC no longer exists — check_sequence_consistency must not
        just trust task.runnables membership. No element of the fixture is valid, so both files are written by hand."""
        model = project_for(tmp_path / "model") / "model"
        _write_yaml(
            model / "tasks" / "Task_10ms.yaml",
            {
                "name": "Task_10ms",
                "period": 0.01,
                "priority": 5,
                "partition": "PARTITION0",
                "runnables": [{"swc": "GhostSWC", "runnable": "GhostRun"}],
            },
        )
        _write_yaml(
            model / "sequences" / "stale.yaml",
            {
                "name": "stale",
                "task": "Task_10ms",
                "steps": [{"swc": "GhostSWC", "runnable": "GhostRun"}],
            },
        )
        result = check_sequence_consistency(str(model))
        assert result.consistent is False
        assert any("GhostSWC" in issue for issue in result.issues)

    def test_stale_task_mapping_unknown_runnable_raises(self, tmp_path):
        component = complete_component({"name": "SpeedCtrlSWC", "group": "body", "type": "application"})
        model = commit_on_scaffold(tmp_path / "model", create("swc", "SpeedCtrlSWC", component))
        _write_yaml(
            model / "tasks" / "Task_10ms.yaml",
            {
                "name": "Task_10ms",
                "period": 0.01,
                "priority": 5,
                "partition": "PARTITION0",
                "runnables": [{"swc": "SpeedCtrlSWC", "runnable": "GhostRun"}],
            },
        )
        _write_yaml(
            model / "sequences" / "stale.yaml",
            {
                "name": "stale",
                "task": "Task_10ms",
                "steps": [{"swc": "SpeedCtrlSWC", "runnable": "GhostRun"}],
            },
        )
        result = check_sequence_consistency(str(model))
        assert result.consistent is False
        assert any("GhostRun" in issue for issue in result.issues)

    def test_out_of_order_steps_raise(self, tmp_path):
        model = _committed_task(tmp_path)
        _write_yaml(
            model / "sequences" / "reordered.yaml",
            {
                "name": "reordered",
                "task": "Task_10ms",
                "steps": [
                    {"swc": "SpeedCtrlSWC", "runnable": "TorqueCalc_Run"},
                    {"swc": "SpeedCtrlSWC", "runnable": "SpeedCtrl_Run"},
                ],
            },
        )
        result = check_sequence_consistency(str(model))
        assert result.consistent is False
        assert any("order" in issue for issue in result.issues)


# ---------------------------------------------------------------------------
# A step is matched by its resolved identity
# ---------------------------------------------------------------------------


class TestTheInstanceIdentity:
    def _model(self, tmp_path, task_runnables: list[dict], *, root: bool = True) -> None:
        from model_builders import write_core, write_root_composition, write_swc, write_task
        from model_files import element_path, write_yaml_file

        write_core(tmp_path, "CORE0")
        write_swc(tmp_path, "Worker", runnables=[{"name": "Run"}, {"name": "Other"}])
        write_swc(tmp_path, "Solo", runnables=[{"name": "Run"}, {"name": "Second"}])
        if root:
            write_root_composition(
                tmp_path,
                [
                    {"name": "left", "composition": "Pair"},
                    {"name": "right", "composition": "Pair"},
                    {"name": "solo", "type": "Solo"},
                ],
            )
        write_yaml_file(
            element_path(tmp_path, "compositions", "Pair"),
            {"name": "Pair", "title": "Pair", "members": [{"name": "worker", "type": "Worker"}]},
        )
        write_task(tmp_path, "Task_A", runnables=task_runnables)

    def _sequence(self, tmp_path, steps: list[dict]) -> list:
        _write_yaml(tmp_path / "sequences" / "cycle.yaml", {"name": "cycle", "task": "Task_A", "steps": steps})
        return list(check_sequence_consistency(str(tmp_path)).records)

    def test_a_step_is_matched_to_its_task_entry_across_selectors(self, tmp_path):
        self._model(tmp_path, [{"swc": "Solo", "runnable": "Run"}, {"instance": "solo", "runnable": "Second"}])
        assert (
            self._sequence(tmp_path, [{"instance": "solo", "runnable": "Run"}, {"swc": "Solo", "runnable": "Second"}])
            == []
        )

    def test_the_order_is_judged_on_the_resolved_identity(self, tmp_path):
        self._model(tmp_path, [{"swc": "Solo", "runnable": "Run"}, {"swc": "Solo", "runnable": "Second"}])
        records = self._sequence(
            tmp_path, [{"instance": "solo", "runnable": "Second"}, {"instance": "solo", "runnable": "Run"}]
        )
        assert [r.rule for r in records] == ["sequence.step-order"]

    def test_one_runnable_shown_twice_through_two_spellings_is_a_resolved_duplicate(self, tmp_path):
        self._model(tmp_path, [{"swc": "Solo", "runnable": "Run"}])
        records = self._sequence(
            tmp_path, [{"swc": "Solo", "runnable": "Run"}, {"instance": "solo", "runnable": "Run"}]
        )
        assert [r.rule for r in records] == ["sequence.resolved-duplicate-step"]
        assert len(records[0].subjects) == 2

    def test_left_and_right_worker_are_two_steps(self, tmp_path):
        self._model(
            tmp_path, [{"instance": "left/worker", "runnable": "Run"}, {"instance": "right/worker", "runnable": "Run"}]
        )
        steps = [{"instance": "left/worker", "runnable": "Run"}, {"instance": "right/worker", "runnable": "Run"}]
        assert self._sequence(tmp_path, steps) == []

    def test_a_step_of_another_occurrence_is_not_mapped(self, tmp_path):
        self._model(tmp_path, [{"instance": "left/worker", "runnable": "Run"}])
        records = self._sequence(tmp_path, [{"instance": "right/worker", "runnable": "Run"}])
        assert [r.rule for r in records] == ["sequence.step-not-mapped"]
        assert records[0].subjects[0].path[-1].value == {"swc": None, "instance": "right/worker", "runnable": "Run"}

    def test_the_runnable_is_checked_on_the_resolved_type(self, tmp_path):
        self._model(tmp_path, [{"instance": "left/worker", "runnable": "Missing"}])
        records = self._sequence(tmp_path, [{"instance": "left/worker", "runnable": "Missing"}])
        assert [r.rule for r in records] == ["sequence.step-unknown-runnable"]
        assert "on SWC 'Worker'" in records[0].message

    @pytest.mark.parametrize(
        ("step", "rule", "field", "message"),
        [
            (
                {"swc": "Worker", "runnable": "Run"},
                "sequence.step-instance-ambiguous",
                "swc",
                "Sequence 'cycle' step 'Worker.Run' names SWC 'Worker' by `swc`, but that type is placed 2 times "
                "below the root composition: 'left/worker', 'right/worker'. Name the occurrence by `instance`.",
            ),
            (
                {"instance": "left/nope", "runnable": "Run"},
                "sequence.step-instance-unknown",
                "instance",
                "Sequence 'cycle' step 'left/nope.Run' names instance 'left/nope', which does not walk from the root "
                "composition to a member: a segment names no member, or descends into a component or an undeclared "
                "composition.",
            ),
            (
                {"instance": "left", "runnable": "Run"},
                "sequence.step-instance-not-a-component",
                "instance",
                "Sequence 'cycle' step 'left.Run' names instance 'left', which ends on a composition member that "
                "instantiates a composition, not a component.",
            ),
        ],
    )
    def test_each_refusal(self, tmp_path, step, rule, field, message):
        from swcraft_tools.diagnostics import Subject, field_step, member_step

        self._model(tmp_path, [{"instance": "left/worker", "runnable": "Run"}])
        (record,) = self._sequence(tmp_path, [step])
        assert record.rule == rule
        assert record.message == message
        triple = {"swc": step.get("swc"), "instance": step.get("instance"), "runnable": "Run"}
        assert record.subjects == (
            Subject("sequences", "cycle", (field_step("steps"), member_step(triple), field_step(field))),
        )

    def test_an_undeclared_swc_placed_twice_is_the_unknown_swc_finding_and_not_an_ambiguity(self, tmp_path):
        """An `swc` naming an undeclared component is `sequence.step-unknown-swc`'s.

        The order between the two findings: this holds although the resolver would refuse it as placed twice."""
        from model_builders import write_root_composition

        self._model(tmp_path, [{"swc": "Ghost", "runnable": "Run"}])
        write_root_composition(tmp_path, [{"name": "ghost_1", "type": "Ghost"}, {"name": "ghost_2", "type": "Ghost"}])
        records = self._sequence(tmp_path, [{"swc": "Ghost", "runnable": "Run"}])
        assert [r.rule for r in records] == ["sequence.step-unknown-swc"]

    def test_a_type_placed_more_than_64_times_lists_the_first_64_paths_and_the_exact_count(self, tmp_path):
        from model_builders import write_root_composition

        self._model(tmp_path, [{"instance": "w0", "runnable": "Run"}])
        write_root_composition(tmp_path, [{"name": f"w{index}", "type": "Worker"} for index in range(70)])
        (record,) = self._sequence(tmp_path, [{"swc": "Worker", "runnable": "Run"}])
        assert record.rule == "sequence.step-instance-ambiguous"
        assert "placed 70 times below the root composition (the first 64 shown): 'w0', 'w1'," in record.message
        assert record.message.count("'w") == 64
        assert "'w63'" in record.message and "'w64'" not in record.message

    def test_under_an_undefined_walk_the_identity_is_syntactic(self, tmp_path):
        self._model(tmp_path, [{"swc": "Solo", "runnable": "Run"}], root=False)
        records = self._sequence(tmp_path, [{"instance": "solo", "runnable": "Run"}])
        # The step's syntactic triple is not the task entry's, and nothing is refused.
        assert [r.rule for r in records] == ["sequence.step-not-mapped"]
