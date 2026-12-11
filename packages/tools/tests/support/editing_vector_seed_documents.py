"""The documents the editing-protocol vectors' seeds are built from.

:class:`Seed` and :class:`SeedEdit`, the element documents and edit tuples more than one seed uses, and the
builders of the documents a seed varies. ``editing_vector_seeds`` composes them into the seed table.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

#: The project name ``examples/basic`` declares, and therefore the passport name
#: every vector gets unless its seed says otherwise.
BASE_PROJECT_NAME = "swcraft-basic-example"


@dataclass(frozen=True)
class SeedEdit:
    """One overlay on the base model, with the rule that motivates it.

    Args:
        path: model-root-relative path (``data_types/implementation/VehicleSpeed_kph.yaml``, or
            a layer directory when the whole layer is being removed).
        reason: what in the vector — or in ``check_cross_layer_consistency`` —
            requires this edit. Never "because the test needs it".
        document: the YAML document to write, or ``None`` to delete *path*.
    """

    path: str
    reason: str
    document: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class Seed:
    """The whole overlay for one vector, keyed by the vector's stable ``name``."""

    reason: str
    edits: tuple[SeedEdit, ...] = ()
    absent_layers: tuple[str, ...] = ()
    project_name: str = BASE_PROJECT_NAME
    baseline_valid: bool = True
    #: Only set where the baseline is deliberately inconsistent; explains why
    #: that is the accepted case rather than a fixture defect.
    baseline_note: str = ""
    #: Set where the seed keeps an element file in a retired directory. Such a
    #: model is not read at all: every request, ``discover`` included, is refused
    #: before it reaches an element, so the fixture has no baseline token
    #: (:func:`baseline_token`) and the consistency check refuses it.
    retired_layout: bool = False


VEHICLE_SPEED_KPH = {
    "name": "VehicleSpeed_kph",
    "kind": "value_type",
    "base": "float32_base",
    "unit": "kph",
    "value_min": 0.0,
    "value_max": 300.0,
    "description": "Vehicle speed in kilometres per hour",
}


#: A second core for the vectors that need one; the budget is the base's own,
#: so nothing about the arithmetic changes.
CORE1_SEEDED = {
    "name": "CORE1",
    "kind": "core",
    "threshold": 0.7,
    "enforcement": "strict",
    "description": "Application core 1",
}


#: The base's own ``CORE0`` and ``RAM0``, field for field, for the vectors that
#: rate one of them or widen what the memory admits. Spelled out rather than
#: read from ``examples/basic`` at import, like every document here.
CORE0_BASE = {
    "name": "CORE0",
    "kind": "core",
    "threshold": 0.7,
    "enforcement": "strict",
    "description": "Application core 0 — 70% CPU load budget from the concept document",
}


RAM0_BASE = {
    "name": "RAM0",
    "kind": "memory",
    "type": "RAM",
    "size": 262144,
    "accessible": ["CORE0"],
    "threshold": 0.8,
    "enforcement": "strict",
    "description": "256 KiB application RAM pool — 80% consumption budget",
}


RAM0_ADMITTING_CORE1 = RAM0_BASE | {"accessible": ["CORE0", "CORE1"]}


#: The base's own ``PARTITION0``, field for field, for the vectors that rate it;
#: and an unrated partition on the seeded ``CORE1``, for the vectors that move a
#: task to the second core -- a task takes its core from its partition.
PARTITION0_BASE = {
    "name": "PARTITION0",
    "kind": "partition",
    "core": "CORE0",
    "description": "The one partition on CORE0, without a level; every task of a single-core project runs in one.",
}


#: A partition's memory-mixing argument, for a seed that rates `PARTITION0` above
#: a component it runs and is about another rule.
PARTITION0_ARGUMENT = "The components share the partition's memory region; the argument is recorded in the safety case."


#: The task's own execution-time argument and a second partition's memory-mixing
#: argument, for the seeds that run `Task_10ms` over two levels:
#: `safety.task-mixed-asil` must be answered for the baseline to be valid, and the
#: partition's argument is a separate statement.
TASK_10MS_ARGUMENT = "The two components are separated in time by the schedule; the argument is in the safety case."


PARTITION1_ARGUMENT = "The partition's components sit in their own memory regions under memory protection."


PARTITION1_SEEDED = {
    "name": "PARTITION1",
    "kind": "partition",
    "core": "CORE1",
    "description": "The partition on the second core, without a level.",
}


#: A minimal ``IVehicleSpeed`` for the vectors that state the interface as
#: already present; the vector that creates it carries its own payload.
IVEHICLE_SPEED_SEEDED = {
    "name": "IVehicleSpeed",
    "kind": "sender_receiver",
    "data_elements": [{"name": "speed_kph", "implementation_type": "float32"}],
    "description": "Vehicle speed",
}


#: The physical view of the vehicle speed signal, an application type. Named
#: `VehicleSpeed_Kph` with a capital `K` so that nothing collides with
#: `VEHICLE_SPEED_KPH` above, the implementation type of the same signal that
#: `create-data-type-alias` authors.
VEHICLE_SPEED_KPH_PHYSICAL = {
    "name": "VehicleSpeed_Kph",
    "kind": "application_type",
    "unit": "kph",
    "conversion": {"factor": 0.1, "offset": 0.0},
    "range": {"min": 0.0, "max": 300.0},
    "description": "Vehicle speed, physical view",
}


#: A second application type, for the pair a change set adds. It declares no
#: `conversion`, which is legal: the three physics fields are independent.
ENGINE_SPEED_RPM = {
    "name": "EngineSpeed_Rpm",
    "kind": "application_type",
    "unit": "rpm",
    "range": {"min": 0.0, "max": 8000.0},
    "description": "Engine speed, physical view",
}


#: The set that pairs the physical view with the implementation type storing it.
PHYSICAL_MAPPING = {
    "name": "PhysicalMapping",
    "maps": [{"application": "VehicleSpeed_Kph", "implementation": "float32"}],
    "description": "The implementation types that store the physical ones",
}


#: A set with no pairs. Legal — a set is a container — and the element the
#: `remove` verb is shown on, because it has no referrer to clear.
LEGACY_MAPPING = {
    "name": "LegacyMapping",
    "maps": [],
    "description": "Declared before the pairs were known",
}


#: One name declared in two layers. Identity is `(layer, name)`, so an
#: application type and an implementation type may share a name. Each states
#: bounds inline, so each generates a `SyntheticTorque_Range` of its own, into the
#: package of its own layer.
SYNTHETIC_TORQUE_APPLICATION = {
    "name": "SyntheticTorque",
    "kind": "application_type",
    "unit": "Nm",
    "range": {"min": -500.0, "max": 500.0},
    "description": "Synthetic torque, physical view",
}


SYNTHETIC_TORQUE_IMPLEMENTATION = {
    "name": "SyntheticTorque",
    "kind": "value_type",
    "base": "float32_base",
    "value_min": -500.0,
    "value_max": 500.0,
    "description": "Synthetic torque, stored",
}


#: The map between the two: both sides spell one name, and each side is
#: resolved in the layer its field targets.
SYNTHETIC_TORQUE_MAPPING = {
    "name": "SyntheticTorqueMapping",
    "maps": [{"application": "SyntheticTorque", "implementation": "SyntheticTorque"}],
    "description": "Pairs the two views of the synthetic torque, which share one name",
}


#: The pair and its map, seeded by the four layer reads of one model.
SAME_NAME_PAIR_EDITS = (
    SeedEdit(
        path="data_types/application/SyntheticTorque.yaml",
        document=SYNTHETIC_TORQUE_APPLICATION,
        reason="`context.existing_elements` states application_types/SyntheticTorque, the pair's physical view.",
    ),
    SeedEdit(
        path="data_types/implementation/SyntheticTorque.yaml",
        document=SYNTHETIC_TORQUE_IMPLEMENTATION,
        reason=(
            "`context.existing_elements` states implementation_types/SyntheticTorque, the pair's stored view under "
            "the same name."
        ),
    ),
    SeedEdit(
        path="data_types/mapping_sets/SyntheticTorqueMapping.yaml",
        document=SYNTHETIC_TORQUE_MAPPING,
        reason="`context.existing_elements` states mapping_sets/SyntheticTorqueMapping, the map between the two.",
    ),
)


#: The data description elements: a unit, the two compu method kinds and a data
#: constraint, each in its own layer under `data_types/`, and the three types that
#: name them by reference — an application type naming the unit, the linear method
#: and the constraint; an enumeration and a value type sharing one texttable.
PROBE_UNIT = {"name": "ProbeNewtonMetre", "display_name": "Nm", "description": "Probe torque unit"}


PROBE_LINEAR = {
    "name": "ProbeTorqueScale",
    "kind": "linear",
    "unit": "ProbeNewtonMetre",
    "factor": 0.5,
    "offset": -100.0,
    "description": "Probe torque scale: physical = internal x 0.5 - 100",
}


PROBE_TABLE = {
    "name": "ProbeGearTable",
    "kind": "texttable",
    "entries": [
        {"name": "ProbePark", "value": 0, "description": "Probe gear parked"},
        {"name": "ProbeDrive", "value": 1, "description": "Probe gear driving"},
    ],
    "description": "Probe gear values",
}


PROBE_LIMITS = {
    "name": "ProbeTorqueLimits",
    "min": -500.0,
    "max": 500.0,
    "level": 0,
    "description": "Probe torque limits",
}


PROBE_TORQUE = {
    "name": "ProbeTorque",
    "kind": "application_type",
    "unit_ref": "ProbeNewtonMetre",
    "compu_method_ref": "ProbeTorqueScale",
    "data_constr_ref": "ProbeTorqueLimits",
    "description": "Probe torque, every property by reference",
}


PROBE_GEAR = {
    "name": "ProbeGear",
    "kind": "enum",
    "compu_method_ref": "ProbeGearTable",
    "description": "Probe gear, its values in a shared table",
}


PROBE_GEAR_RAW = {
    "name": "ProbeGearRaw",
    "kind": "value_type",
    "base": "uint8_base",
    "compu_method_ref": "ProbeGearTable",
    "description": "Probe gear, stored, naming the same table",
}


#: The seven elements, seeded by the data description element reads and the removal.
DATA_DESCRIPTION_ELEMENT_EDITS = (
    SeedEdit(
        path="data_types/units/ProbeNewtonMetre.yaml",
        document=PROBE_UNIT,
        reason="`context.existing_elements` states units/ProbeNewtonMetre, the unit two elements name.",
    ),
    SeedEdit(
        path="data_types/compu_methods/ProbeTorqueScale.yaml",
        document=PROBE_LINEAR,
        reason="`context.existing_elements` states compu_methods/ProbeTorqueScale, a linear method naming the unit.",
    ),
    SeedEdit(
        path="data_types/compu_methods/ProbeGearTable.yaml",
        document=PROBE_TABLE,
        reason="`context.existing_elements` states compu_methods/ProbeGearTable, the table two types share.",
    ),
    SeedEdit(
        path="data_types/constraints/ProbeTorqueLimits.yaml",
        document=PROBE_LIMITS,
        reason="`context.existing_elements` states data_constraints/ProbeTorqueLimits, the limits the type names.",
    ),
    SeedEdit(
        path="data_types/application/ProbeTorque.yaml",
        document=PROBE_TORQUE,
        reason="`context.existing_elements` states application_types/ProbeTorque, naming the unit, method and limits.",
    ),
    SeedEdit(
        path="data_types/application/ProbeGear.yaml",
        document=PROBE_GEAR,
        reason="`context.existing_elements` states application_types/ProbeGear, an enumeration naming the table.",
    ),
    SeedEdit(
        path="data_types/implementation/ProbeGearRaw.yaml",
        document=PROBE_GEAR_RAW,
        reason="`context.existing_elements` states implementation_types/ProbeGearRaw, a value type naming the table.",
    ),
)


#: The link a seeded component carries to the base's one requirement: the link
#: lives in the component's own document, so a seed that adds or replaces an SWC
#: writes it there, as the base's own files do.
EXAMPLE_LINK = "REQ_EXAMPLE_001@1"


#: An interface whose one data element is typed by the application type, so that
#: a port on it makes its component speak a physical type — the condition
#: `data-type.application-type-unmapped` reads.
IPHYSICAL_SPEED = {
    "name": "IPhysicalSpeed",
    "kind": "sender_receiver",
    "data_elements": [{"name": "speed", "application_type": "VehicleSpeed_Kph"}],
    "description": "Vehicle speed, physical view",
}


#: An implementation data type another file of the delivery declares, carried
#: as a stub — its source path and its `DEST`, nothing of its content.
FOREIGN_SPEED_TYPE_STUB = {
    "name": "ForeignSpeed_T",
    "kind": "external_type",
    "external_ref": "/Foreign/ImplementationDataTypes/ForeignSpeed_T",
    "external_dest": "IMPLEMENTATION-DATA-TYPE",
}


#: The base's own `ExampleSWC` with a second port on `IPhysicalSpeed` and the one
#: `data_type_mappings` entry that covers what that port speaks. Spelled out
#: rather than derived from `example_swc`, like every document here.
EXAMPLE_SWC_SPEAKING_A_PHYSICAL_TYPE = {
    "name": "ExampleSWC",
    "type": "application",
    "description": "Example software component for testing and demonstration",
    "ports": [
        {
            "name": "pOut",
            "direction": "provide",
            "interface": "IExample",
            "description": "Example output port providing data",
        },
        {
            "name": "pPhysical",
            "direction": "provide",
            "interface": "IPhysicalSpeed",
            "description": "Publishes the physical vehicle speed",
        },
    ],
    "runnables": [
        {
            "name": "ExampleRun",
            "min_start_interval": 0.01,
            "events": [{"type": "timing", "period": 0.01}],
        }
    ],
    "memory": {"RAM0": 2048},
    "handle_termination_and_restart": "no_support",
    "data_type_mappings": ["PhysicalMapping"],
    "satisfies": [EXAMPLE_LINK],
}


#: The member-path seed: the base's sender-receiver traffic written down as
#: runnable accesses, with one consumer behind a delegation and one data element
#: typed by a mapped application type. The provider writes the physical speed
#: from two runnables, so the owner chain (`through`) is what tells two rows of
#: one `(port, element)` pair apart.
EXAMPLE_SWC_WRITING = {
    "name": "ExampleSWC",
    "type": "application",
    "description": "Example software component for testing and demonstration",
    "ports": [
        {
            "name": "pOut",
            "direction": "provide",
            "interface": "IExample",
            "description": "Example output port providing data",
        },
        {
            "name": "pPhysical",
            "direction": "provide",
            "interface": "IPhysicalSpeed",
            "description": "Publishes the physical vehicle speed",
        },
    ],
    "runnables": [
        {
            "name": "ExampleRun",
            "min_start_interval": 0.01,
            "events": [{"type": "timing", "period": 0.01}],
            "writes": [{"port": "pOut", "element": "value"}, {"port": "pPhysical", "element": "speed"}],
        },
        {
            "name": "ExampleSlowRun",
            "min_start_interval": 0.1,
            "events": [{"type": "timing", "period": 0.1}],
            "writes": [{"port": "pPhysical", "element": "speed"}],
        },
    ],
    "memory": {"RAM0": 2048},
    "handle_termination_and_restart": "no_support",
    "data_type_mappings": ["PhysicalMapping"],
    "satisfies": [EXAMPLE_LINK],
}


#: The base's consumer, reading both signals through its own two ports.
EXAMPLE_CONSUMER_SWC_READING = {
    "name": "ExampleConsumerSWC",
    "type": "application",
    "description": "Example software component consuming data from ExampleSWC",
    "ports": [
        {
            "name": "rIn",
            "direction": "require",
            "interface": "IExample",
            "description": "Example input port requiring data",
        },
        {
            "name": "rPhysical",
            "direction": "require",
            "interface": "IPhysicalSpeed",
            "description": "Receives the physical vehicle speed",
        },
    ],
    "runnables": [
        {
            "name": "ExampleConsumerRun",
            "min_start_interval": 0.01,
            "events": [{"type": "timing", "period": 0.01}],
            "reads": [{"port": "rIn", "element": "value"}, {"port": "rPhysical", "element": "speed"}],
        }
    ],
    "memory": {"RAM0": 1536},
    "handle_termination_and_restart": "no_support",
    "data_type_mappings": ["PhysicalMapping"],
    "satisfies": [EXAMPLE_LINK],
}


#: The composition the consumer stands in, one level below the root, with a
#: boundary port per signal delegated to the consumer's own.
CONSUMER_GROUP = {
    "name": "ConsumerGroup",
    "title": "Consumer group",
    "description": "Holds the consumer behind two delegated boundary ports",
    "ports": [
        {"name": "rIn", "direction": "require", "interface": "IExample"},
        {"name": "rPhysical", "direction": "require", "interface": "IPhysicalSpeed"},
    ],
    "members": [{"name": "ExampleConsumerSWC", "type": "ExampleConsumerSWC"}],
    "delegations": [
        {"name": "rIn_to_consumer", "port": "rIn", "member": "ExampleConsumerSWC", "member_port": "rIn"},
        {
            "name": "rPhysical_to_consumer",
            "port": "rPhysical",
            "member": "ExampleConsumerSWC",
            "member_port": "rPhysical",
        },
    ],
}


#: The root, placing the provider and the group.
ROOT_WITH_CONSUMER_GROUP = {
    "name": "Root",
    "title": "Root composition",
    "root": True,
    "members": [
        {"name": "ExampleSWC", "type": "ExampleSWC"},
        {"name": "ConsumerGroup", "composition": "ConsumerGroup"},
    ],
}


#: The two connectors, each from the provider into the group's boundary.
EXAMPLE_TO_CONSUMER_GROUP = {
    "name": "Example_to_Consumer",
    "from": {"swc": "ExampleSWC", "port": "pOut"},
    "to": {"composition": "ConsumerGroup", "port": "rIn"},
    "description": "ExampleSWC provides IExample data to the consumer group",
}


PHYSICAL_TO_CONSUMER_GROUP = {
    "name": "Physical_to_Consumer",
    "from": {"swc": "ExampleSWC", "port": "pPhysical"},
    "to": {"composition": "ConsumerGroup", "port": "rPhysical"},
    "description": "ExampleSWC provides the physical speed to the consumer group",
}


#: The pilot seed's edits, shared by every vector written against it.
RUNNABLE_ACCESS_EDITS = (
    SeedEdit(
        path="data_types/application/VehicleSpeed_Kph.yaml",
        document=VEHICLE_SPEED_KPH_PHYSICAL,
        reason="`context.existing_elements` states application_types/VehicleSpeed_Kph, the physical speed's type.",
    ),
    SeedEdit(
        path="data_types/mapping_sets/PhysicalMapping.yaml",
        document=PHYSICAL_MAPPING,
        reason=(
            "`context.existing_elements` states mapping_sets/PhysicalMapping. Both components speak the "
            "application type, so `data-type.application-type-unmapped` requires the pair they name."
        ),
    ),
    SeedEdit(
        path="interfaces/IPhysicalSpeed.yaml",
        document=IPHYSICAL_SPEED,
        reason="`context.existing_elements` states interfaces/IPhysicalSpeed, the interface of the second signal.",
    ),
    SeedEdit(
        path="swc/example/ExampleSWC.yaml",
        document=EXAMPLE_SWC_WRITING,
        reason="`context.existing_elements` states the provider's two runnables and the three writes they declare.",
    ),
    SeedEdit(
        path="swc/example/ExampleConsumerSWC.yaml",
        document=EXAMPLE_CONSUMER_SWC_READING,
        reason="`context.existing_elements` states the consumer's second port and the two reads its runnable declares.",
    ),
    SeedEdit(
        path="compositions/ConsumerGroup.yaml",
        document=CONSUMER_GROUP,
        reason="`context.existing_elements` states compositions/ConsumerGroup, the delegation the consumer is behind.",
    ),
    SeedEdit(
        path="compositions/Root.yaml",
        document=ROOT_WITH_CONSUMER_GROUP,
        reason=(
            "`rule:composition.connector-endpoint-not-a-member`: each connector's endpoints must be members of "
            "the root, which now places the group instead of the consumer."
        ),
    ),
    SeedEdit(
        path="connectors/Example_to_Consumer.yaml",
        document=EXAMPLE_TO_CONSUMER_GROUP,
        reason="The base's connector, re-pointed at the group's boundary port: the root no longer places the consumer.",
    ),
    SeedEdit(
        path="connectors/Physical_to_Consumer.yaml",
        document=PHYSICAL_TO_CONSUMER_GROUP,
        reason="`context.existing_elements` states connectors/Physical_to_Consumer, the second signal's connector.",
    ),
)


def requirement_document(asil: str | None = None) -> dict[str, Any]:
    """``REQ_EXAMPLE_001``, allocating *asil* when one is given.

    The requirement names no component (each component names it in
    ``satisfies``), so a seed rewrites this file only to allocate a level.
    """
    document: dict[str, Any] = {
        "id": "REQ_EXAMPLE_001",
        "title": "Example requirement for ExampleSWC",
        "description": "The system shall provide example functionality via ExampleSWC.",
        "req_type": "req",
        "version": 1,
        "source": "architecture",
    }
    if asil is not None:
        document["asil"] = asil
    return document


def root_composition_document(members: Sequence[str]) -> dict[str, Any]:
    """The base's root composition with *members* replaced, each named after its type.

    ``rule:composition.connector-endpoint-not-a-member`` requires every connector
    endpoint to name a type the composition places, so a seed that adds an SWC a
    connector names has to place it here too.
    """
    return {
        "name": "Root",
        "title": "Root composition",
        "root": True,
        "members": [{"name": name, "type": name} for name in members],
    }


#: How many ports ``WideSWC`` carries. Chosen by measurement, not by taste: the
#: ``swc`` layer's ``full`` publication has to exceed
#: ``read.RESPONSE_BUDGET_WIRE_BYTES`` (80 000 **wire** bytes) while its
#: ``summary`` and its ``index`` stay far under it, so that
#: ``negative/read-layer-full-over-budget.json``'s refusal offers a chain that
#: really answers. Sized with room: 800 ports measure 139 850 wire bytes, a 75 %
#: margin, so narrowing what a port publishes by one field cannot flip a shipped
#: negative vector into an answered one; ``summary`` and ``index`` grow with the
#: width by no more than the count they carry.
WIDE_SWC_PORTS = 800


def _wide_swc() -> dict[str, Any]:
    """One ordinary, valid component that is merely very wide.

    Every port binds the base's own ``IExample``, so the vector isolates the one
    thing it is about: the size of a ``full`` layer read.
    """
    return {
        "name": "WideSWC",
        "type": "application",
        "description": "A component wide enough that a full layer read does not fit in one response",
        "ports": [
            {
                "name": f"p{index:03d}",
                "direction": "provide" if index % 2 == 0 else "require",
                "interface": "IExample",
            }
            for index in range(WIDE_SWC_PORTS)
        ],
        "memory": {"RAM0": 1024},
        "handle_termination_and_restart": "no_support",
        "satisfies": [EXAMPLE_LINK],
    }


#: The edit that makes the base model wide, shared by the two seeds whose subject
#: is size — a ``full`` layer read and a join's product — so the two vectors read
#: one model.
WIDE_SWC_EDITS = (
    SeedEdit(
        path="swc/example/WideSWC.yaml",
        document=_wide_swc(),
        reason=(
            "`context.existing_elements` states swc/WideSWC, and its width is what puts the "
            "layer's `full` publication, and its ports' join with themselves, over the response budget."
        ),
    ),
)


def example_swc(events: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """``ExampleSWC`` with its runnable's ``events`` list replaced."""
    return {
        "name": "ExampleSWC",
        "type": "application",
        "description": "Example software component for testing and demonstration",
        "ports": [
            {
                "name": "pOut",
                "direction": "provide",
                "interface": "IExample",
                "description": "Example output port providing data",
            }
        ],
        "runnables": [
            {
                "name": "ExampleRun",
                "min_start_interval": 0.01,
                "events": [dict(event) for event in events],
            }
        ],
        "memory": {"RAM0": 2048},
        "handle_termination_and_restart": "no_support",
        "satisfies": [EXAMPLE_LINK],
    }


#: ``Task_10ms`` running a runnable of both components, which the base does not,
#: for the vectors about ``safety.task-mixed-asil``: a task mixes the levels of the
#: components it runs.
TASK_10MS_BOTH_RUNNABLES: dict[str, Any] = {
    "name": "Task_10ms",
    "period": 0.01,
    "priority": 5,
    "partition": "PARTITION0",
    "wcet": "1200us",
    "description": "10 ms application task",
    "runnables": [
        {"swc": "ExampleConsumerSWC", "runnable": "ExampleConsumerRun"},
        {"swc": "ExampleSWC", "runnable": "ExampleRun"},
    ],
}


#: The eleven value types the base ships that ``read-data-types-layer`` does not
#: name. Every one but ``float32`` goes, because ``float32`` is the one
#: ``IExample``'s data element is typed by and ``IExample`` stays.
_UNNAMED_VALUE_TYPES = (
    "bool",
    "boolean",
    "float64",
    "int8",
    "int16",
    "int32",
    "int64",
    "uint8",
    "uint16",
    "uint32",
    "uint64",
)


#: The data types the base ships that ``read-data-types-layer`` does not name:
#: the eleven value types above. Its expected response is the layer's whole
#: content, so everything it does not list has to go; the base types are a layer
#: of their own, which the read does not address, so they stay.
UNNAMED_DATA_TYPES = _UNNAMED_VALUE_TYPES


#: The base on two partitions, for ``partitions`` and ``crossing_ends``: the
#: base runs ``ExampleConsumerSWC`` in ``PARTITION0`` (on ``CORE0``) and
#: ``ExampleSWC`` in no task, so no connector crosses a partition. These edits
#: add ``CORE1`` with ``PARTITION1`` on it and a task there running
#: ``ExampleSWC``, which makes ``Example_to_Consumer`` cross from
#: ``PARTITION1`` to ``PARTITION0``, and a third component no task runs. One
#: partition per component (``task.instance-in-multiple-partitions``).
PARTITIONED_EDITS = (
    SeedEdit(
        path="hardware/CORE1.yaml",
        document={"name": "CORE1", "kind": "core", "threshold": 0.7, "description": "A second application core"},
        reason="`context.existing_elements` states hardware/CORE1, the core PARTITION1 is on.",
    ),
    SeedEdit(
        path="hardware/PARTITION1.yaml",
        document={
            "name": "PARTITION1",
            "kind": "partition",
            "core": "CORE1",
            "description": "The partition on CORE1",
        },
        reason="`context.existing_elements` states hardware/PARTITION1, the provider's partition.",
    ),
    SeedEdit(
        path="hardware/RAM0.yaml",
        document={
            "name": "RAM0",
            "kind": "memory",
            "type": "RAM",
            "size": 262144,
            "accessible": ["CORE0", "CORE1"],
            "threshold": 0.8,
            "enforcement": "strict",
            "description": "256 KiB application RAM pool, shared by both cores",
        },
        reason=(
            "`hardware.unreachable-memory`: ExampleSWC budgets RAM0 and now runs on CORE1, so CORE1 must reach it."
        ),
    ),
    SeedEdit(
        path="tasks/Task_10ms_P1.yaml",
        document={
            "name": "Task_10ms_P1",
            "period": 0.01,
            "priority": 5,
            "partition": "PARTITION1",
            "wcet": "1000us",
            "description": "10 ms task in PARTITION1",
            "runnables": [{"swc": "ExampleSWC", "runnable": "ExampleRun"}],
        },
        reason="`context.summary` states the task running ExampleSWC in PARTITION1.",
    ),
    SeedEdit(
        path="swc/example/UnplacedSWC.yaml",
        document={
            "name": "UnplacedSWC",
            "type": "application",
            "description": "A component no task runs",
            "memory": {"RAM0": 512},
            "handle_termination_and_restart": "no_support",
            "satisfies": [EXAMPLE_LINK],
        },
        reason="`context.existing_elements` states swc/UnplacedSWC, the component no partition runs.",
    ),
)
