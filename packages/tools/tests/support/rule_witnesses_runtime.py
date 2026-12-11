"""The witness rows of the scheduling, hardware and safety rules.

The prefixes ``task``, ``sequence``, ``hardware`` and ``safety``.

Each builder breaks a copy of ``examples/basic/model`` once. The budget rules start as resource analysis findings
and are re-emitted by the validator; their rows name the finding's function as their site.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

from rule_witnesses import (
    CONSUMER,
    INTERFACES,
    PROVIDER,
    REQUIREMENT,
    REQUIREMENTS,
    ROOT,
    SR_INTERFACE,
    SWC,
    Build,
    Document,
    Witness,
    change,
    one,
    put,
)

TASKS = "tasks"
SEQUENCES = "sequences"
HARDWARE = "hardware"

RESOURCES = "swcraft_tools.resource_analysis"

_TASK = "tasks/Task_10ms.yaml"
_SEQUENCE = "sequences/task10ms_consumer_cycle.yaml"
_PARTITION = "hardware/PARTITION0.yaml"
_CORE = "hardware/CORE0.yaml"
_RAM = "hardware/RAM0.yaml"


def _edit(relative: str, mutate: Callable[[Document], object]) -> Build:
    return lambda root: change(root, relative, mutate)


def _both(*builds: Build) -> Build:
    def build(root: Path) -> None:
        for each in builds:
            each(root)

    return build


def _again(relative: str, again: str) -> Build:
    """Write the element of *relative* a second time, as *again*."""

    def build(root: Path) -> None:
        change(root, relative, lambda d: put(root, again, d))

    return build


def _instance_on_a_composition(relative: str, field_name: str) -> Build:
    """An ``instance`` entry whose path ends on a member instantiating a composition."""
    return _both(
        lambda root: put(
            root,
            "compositions/ProbeInner.yaml",
            {"name": "ProbeInner", "title": "Probe", "members": [{"name": "inner", "type": "ExampleSWC"}]},
        ),
        _edit(ROOT, lambda d: d["members"].append({"name": "probe", "composition": "ProbeInner"})),
        _edit(relative, lambda d: d[field_name].append({"instance": "probe", "runnable": "ExampleRun"})),
    )


_SECOND_CONSUMER = _edit(ROOT, lambda d: d["members"].append({"name": "ConsumerTwo", "type": "ExampleConsumerSWC"}))
_PROVIDER_RUN = {"swc": "ExampleSWC", "runnable": "ExampleRun"}


def _task_rows() -> dict[str, tuple[Witness, ...]]:
    split_task = {
        "name": "Task_20ms",
        "period": 0.02,
        "priority": 4,
        "partition": "PARTITION1",
        "wcet": "10us",
        "runnables": [{"swc": "ExampleConsumerSWC", "runnable": "ExampleConsumerSplitRun"}],
    }
    second_task = {
        "name": "Task_5ms",
        "period": 0.005,
        "priority": 6,
        "partition": "PARTITION0",
        "wcet": "10us",
        "runnables": [{"swc": "ExampleConsumerSWC", "runnable": "ExampleConsumerRun"}],
    }
    return {
        "task.duplicate-name": one(_again(_TASK, "tasks/again.yaml"), TASKS),
        "task.resolved-duplicate-runnable": one(
            _edit(
                _TASK,
                lambda d: d["runnables"].append({"instance": "ExampleConsumerSWC", "runnable": "ExampleConsumerRun"}),
            ),
            TASKS,
        ),
        "task.mapping-unknown-swc": one(_edit(_TASK, lambda d: d["runnables"][0].update(swc="Nope")), TASKS),
        "task.instance-ambiguous": one(_SECOND_CONSUMER, TASKS),
        "task.instance-not-a-component": one(_instance_on_a_composition(_TASK, "runnables"), TASKS),
        "task.instance-unknown": one(
            _edit(_TASK, lambda d: d["runnables"].append({"instance": "NoSuchMember", "runnable": "ExampleRun"})),
            TASKS,
        ),
        "task.mapping-unknown-runnable": one(_edit(_TASK, lambda d: d["runnables"][0].update(runnable="Nope")), TASKS),
        "task.runnable-period-not-multiple": one(
            _edit(CONSUMER, lambda d: d["runnables"][0]["events"][0].update(period=0.015)), SWC, TASKS
        ),
        "task.runnable-mapped-to-multiple-tasks": one(
            lambda root: put(root, "tasks/Task_5ms.yaml", second_task), TASKS
        ),
        "task.instance-in-multiple-partitions": one(
            _both(
                _edit(CONSUMER, lambda d: d["runnables"].append({"name": "ExampleConsumerSplitRun"})),
                lambda root: put(
                    root, "hardware/PARTITION1.yaml", {"name": "PARTITION1", "kind": "partition", "core": "CORE0"}
                ),
                lambda root: put(root, "tasks/Task_20ms.yaml", split_task),
            ),
            TASKS,
        ),
        "task.runnable-cost-exceeds-task": one(
            _edit(CONSUMER, lambda d: d["runnables"][0].update(wcet="5000us", wcet_type="gross")), SWC, TASKS
        ),
    }


def _sequence_rows() -> dict[str, tuple[Witness, ...]]:
    def step(**fields: str) -> Build:
        return _edit(_SEQUENCE, lambda d: d["steps"].append(fields))

    return {
        "sequence.duplicate-name": one(_again(_SEQUENCE, "sequences/again.yaml"), SEQUENCES),
        "sequence.unknown-task": one(_edit(_SEQUENCE, lambda d: d.update(task="Nope")), SEQUENCES),
        "sequence.resolved-duplicate-step": one(
            step(instance="ExampleConsumerSWC", runnable="ExampleConsumerRun"), SEQUENCES
        ),
        "sequence.step-instance-ambiguous": one(_SECOND_CONSUMER, SEQUENCES),
        "sequence.step-instance-not-a-component": one(_instance_on_a_composition(_SEQUENCE, "steps"), SEQUENCES),
        "sequence.step-instance-unknown": one(step(instance="NoSuchMember", runnable="ExampleRun"), SEQUENCES),
        "sequence.step-not-mapped": one(step(**_PROVIDER_RUN), SEQUENCES),
        # The unknown-name rules are asked only of a step the task maps, so the task names the same pair.
        "sequence.step-unknown-swc": one(
            _both(
                _edit(_TASK, lambda d: d["runnables"][0].update(swc="Nope")),
                _edit(_SEQUENCE, lambda d: d["steps"][0].update(swc="Nope")),
            ),
            SEQUENCES,
        ),
        "sequence.step-unknown-runnable": one(
            _both(
                _edit(_TASK, lambda d: d["runnables"][0].update(runnable="Nope")),
                _edit(_SEQUENCE, lambda d: d["steps"][0].update(runnable="Nope")),
            ),
            SEQUENCES,
        ),
        "sequence.step-order": one(
            _both(
                _edit(_TASK, lambda d: d["runnables"].append(_PROVIDER_RUN)),
                _edit(_SEQUENCE, lambda d: d["steps"].insert(0, _PROVIDER_RUN)),
            ),
            SEQUENCES,
        ),
    }


def _hardware_rows() -> dict[str, tuple[Witness, ...]]:
    return {
        "hardware.layer-absent": one(lambda root: shutil.rmtree(root / "hardware"), HARDWARE),
        "hardware.no-processor": one(lambda root: (root / "hardware" / "CPU.yaml").unlink(), HARDWARE),
        "hardware.multiple-processors": one(
            lambda root: put(root, "hardware/CPU2.yaml", {"name": "CPU2", "kind": "processor"}), HARDWARE
        ),
        "hardware.duplicate-name": one(_again(_CORE, "hardware/CORE0_again.yaml"), HARDWARE),
        "hardware.undeclared-partition": one(_edit(_TASK, lambda d: d.update(partition="PARTITION9")), HARDWARE, TASKS),
        "hardware.partition-not-a-partition": one(_edit(_TASK, lambda d: d.update(partition="RAM0")), TASKS),
        "hardware.partition-undeclared-core": one(_edit(_PARTITION, lambda d: d.update(core="CORE9")), HARDWARE),
        "hardware.partition-core-not-a-core": one(_edit(_PARTITION, lambda d: d.update(core="RAM0")), HARDWARE),
        "hardware.undeclared-memory": one(_edit(PROVIDER, lambda d: d["memory"].update(RAM9=1)), HARDWARE, SWC),
        "hardware.memory-not-a-memory": one(_edit(PROVIDER, lambda d: d["memory"].update(CORE0=1)), SWC),
        "hardware.accessible-undeclared-core": one(_edit(_RAM, lambda d: d["accessible"].append("CORE9")), HARDWARE),
        "hardware.accessible-not-a-core": one(_edit(_RAM, lambda d: d["accessible"].append("CPU")), HARDWARE),
        "hardware.unreachable-memory": one(
            _both(
                lambda root: put(root, "hardware/CORE1.yaml", {"name": "CORE1", "kind": "core", "threshold": 0.7}),
                lambda root: put(
                    root, "hardware/PARTITION1.yaml", {"name": "PARTITION1", "kind": "partition", "core": "CORE1"}
                ),
                _edit(_TASK, lambda d: d.update(partition="PARTITION1")),
            ),
            HARDWARE,
            TASKS,
        ),
    }


def _budget_rows() -> dict[str, tuple[Witness, ...]]:
    cpu = (RESOURCES, "_analyze_cpu_core")
    memory = (RESOURCES, "_analyze_memory")
    # A higher number is more urgent: the longer period outranking the shorter is the inversion.
    inverted = {"name": "Task_20ms", "period": 0.02, "priority": 9, "partition": "PARTITION0", "wcet": "10us"}
    return {
        "hardware.missing-budget": (
            Witness.of(_edit(_TASK, lambda d: d.pop("wcet")), TASKS, site=cpu),
            Witness.of(_edit(PROVIDER, lambda d: d.pop("memory")), SWC, site=memory),
        ),
        "hardware.threshold-breach": (
            Witness.of(_edit(_TASK, lambda d: d.update(wcet="9000us")), HARDWARE, TASKS, site=cpu),
            Witness.of(_edit(PROVIDER, lambda d: d["memory"].update(RAM0=250000)), HARDWARE, SWC, site=memory),
        ),
        "hardware.rate-monotonic-violation": one(lambda root: put(root, "tasks/Task_20ms.yaml", inverted), TASKS),
    }


def _safety_rows() -> dict[str, tuple[Witness, ...]]:
    allocated = _edit(REQUIREMENT, lambda d: d.update(asil="D"))
    return {
        "safety.component-below-requirements": one(
            _both(allocated, _edit(PROVIDER, lambda d: d.update(asil="A"))), REQUIREMENTS, SWC
        ),
        "safety.provider-below-element": one(
            _both(
                _edit(SR_INTERFACE, lambda d: d["data_elements"][0].update(asil="D")),
                _edit(REQUIREMENT, lambda d: d.update(asil="A")),
            ),
            INTERFACES,
            REQUIREMENTS,
            SWC,
        ),
        "safety.consumer-above-element": one(
            _both(
                _edit(SR_INTERFACE, lambda d: d["data_elements"][0].update(asil="A")),
                allocated,
            ),
            INTERFACES,
            REQUIREMENTS,
            SWC,
        ),
        "safety.measure-unknown-element": one(
            _edit(CONSUMER, lambda d: d["ports"][0].update(measures={"nope": "end-to-end protection"})), SWC
        ),
        "safety.measure-on-provide-port": one(
            _edit(PROVIDER, lambda d: d["ports"][0].update(measures={"value": "end-to-end protection"})), SWC
        ),
        "safety.measure-blank": one(_edit(CONSUMER, lambda d: d["ports"][0].update(measures={"value": " "})), SWC),
        "safety.task-mixed-asil": one(
            _both(
                _edit(_TASK, lambda d: d["runnables"].append(_PROVIDER_RUN)),
                _edit(PROVIDER, lambda d: d.update(asil="D")),
                _edit(REQUIREMENT, lambda d: d.update(asil="A")),
            ),
            REQUIREMENTS,
            SWC,
            TASKS,
        ),
        "safety.partition-on-unqualified-core": one(
            _both(
                _edit(_CORE, lambda d: d.update(asil_capability="A")),
                _edit(_PARTITION, lambda d: d.update(asil="D")),
            ),
            HARDWARE,
        ),
        "safety.memory-below-component": one(
            _both(
                _edit(_RAM, lambda d: d.update(asil_capability="QM")),
                _edit(PROVIDER, lambda d: d.update(asil="B")),
                _edit(REQUIREMENT, lambda d: d.update(asil="B")),
            ),
            HARDWARE,
            REQUIREMENTS,
            SWC,
        ),
        "safety.component-above-partition": one(
            _both(
                _edit(_PARTITION, lambda d: d.update(asil="A")),
                allocated,
            ),
            HARDWARE,
            REQUIREMENTS,
            SWC,
        ),
        "safety.component-below-partition": one(_edit(_PARTITION, lambda d: d.update(asil="D")), HARDWARE, SWC),
        "safety.partition-memory-below-level": one(
            _both(
                _edit(_PARTITION, lambda d: d.update(asil="B")),
                _edit(_RAM, lambda d: d.update(asil_capability="A")),
                _edit(CONSUMER, lambda d: d.update(asil="B")),
            ),
            HARDWARE,
            SWC,
        ),
        "safety.trusted-partition-below-processor-level": one(
            _both(
                _edit(_PARTITION, lambda d: d.update(asil="B", trust="trusted")),
                lambda root: put(
                    root,
                    "hardware/PARTITION_HIGH.yaml",
                    {"name": "PARTITION_HIGH", "kind": "partition", "core": "CORE0", "asil": "D"},
                ),
            ),
            HARDWARE,
        ),
        "safety.trusted-partition-unrated": one(
            _both(
                _edit(_PARTITION, lambda d: d.update(trust="trusted")),
                lambda root: put(
                    root,
                    "hardware/PARTITION_HIGH.yaml",
                    {"name": "PARTITION_HIGH", "kind": "partition", "core": "CORE0", "asil": "D"},
                ),
            ),
            HARDWARE,
        ),
    }


#: ``rule -> its rows``.
RUNTIME_WITNESSES: dict[str, tuple[Witness, ...]] = {
    **_task_rows(),
    **_sequence_rows(),
    **_hardware_rows(),
    **_budget_rows(),
    **_safety_rows(),
}
