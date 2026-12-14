"""The seed table of the editing-protocol vectors: one :class:`Seed` per vector, keyed by its ``name``.

``editing_vector_fixtures`` builds each vector's model from it; the shared documents are in
``editing_vector_seed_documents``.
"""

from __future__ import annotations

from editing_vector_seed_documents import (
    CORE0_BASE,
    CORE1_SEEDED,
    DATA_DESCRIPTION_ELEMENT_EDITS,
    ENGINE_SPEED_RPM,
    EXAMPLE_LINK,
    EXAMPLE_SWC_SPEAKING_A_PHYSICAL_TYPE,
    FOREIGN_SPEED_TYPE_STUB,
    IPHYSICAL_SPEED,
    IVEHICLE_SPEED_SEEDED,
    LEGACY_MAPPING,
    PARTITION0_ARGUMENT,
    PARTITION0_BASE,
    PARTITION1_ARGUMENT,
    PARTITION1_SEEDED,
    PARTITIONED_EDITS,
    PHYSICAL_MAPPING,
    RAM0_ADMITTING_CORE1,
    RAM0_BASE,
    RUNNABLE_ACCESS_EDITS,
    SAME_NAME_PAIR_EDITS,
    SYNTHETIC_TORQUE_IMPLEMENTATION,
    SYNTHETIC_TORQUE_MAPPING,
    TASK_10MS_ARGUMENT,
    TASK_10MS_BOTH_RUNNABLES,
    UNNAMED_DATA_TYPES,
    VEHICLE_SPEED_KPH,
    VEHICLE_SPEED_KPH_PHYSICAL,
    WIDE_SWC_EDITS,
    Seed,
    SeedEdit,
    example_swc,
    requirement_document,
    root_composition_document,
)

SEEDS: dict[str, Seed] = {
    # --- examples ---------------------------------------------------------
    "discover-project-all-layers-present": Seed(
        reason="`layers_present` lists all fifteen; the base already has them.",
    ),
    "discover-project-baseline": Seed(
        reason=(
            "The same base as `discover-project-all-layers-present` and deliberately the same model and the same "
            "request: the two differ by the CHANNEL. This one is replayed under the MCP server's "
            '`discover_default="baseline"` (`HOST_CHANNEL_VECTORS`), so it records what the agent host receives '
            "for a project-wide `discover` naming no form: the passport, the `reads` block and the token."
        ),
    ),
    "discover-project-full-over-budget": Seed(
        reason=(
            "The same base as the vector above and deliberately the same model: the two differ by the REQUEST "
            '(`form: "full"`) and not by the project. `summary` is the default and strips every descriptor '
            "`description`, `full` is on request, and the contract's size (its composite collections and member "
            "kinds) puts the project-wide `full` over the budget: it is a REFUSAL on every project, because the "
            "size is the contract's and not the model's."
        ),
    ),
    **{
        f"discover-layer-{layer.replace('_', '-')}-full": Seed(
            reason=(
                "`layers_present` lists all fifteen; the base already has them. One of the fifteen per-layer `full` "
                "discoveries that carry the shipped contract prose, because the project-wide `full` is a refusal — "
                "exactly the requests that refusal hints after its `summary` step."
            ),
        )
        for layer in (
            "swc",
            "interfaces",
            "connectors",
            "implementation_types",
            "mapping_sets",
            "requirements",
            "compositions",
            "tasks",
            "sequences",
            "hardware",
            "base_types",
            "application_types",
            "units",
            "compu_methods",
            "data_constraints",
        )
    },
    "discover-layer-implementation-types": Seed(
        reason="`layers_present` lists all fifteen; the base already has them.",
    ),
    "discover-layer-hardware": Seed(
        reason="`layers_present` lists all fifteen; the base already has them, `hardware/` included.",
    ),
    "discover-layer-hardware-absent": Seed(
        reason=(
            "The one seed that removes a layer. `hardware/` is MANDATORY, so its absence is a project "
            "defect rather than an opted-out regime — the state `check-model` reports as "
            "`hardware.layer-absent` — and discovery is what tells a client so while publishing the "
            "inventory it needs to author the first element. A passport naming a project migrated from "
            "an earlier release rather than the basic example."
        ),
        absent_layers=("hardware",),
        project_name="swcraft-migrated-project",
        baseline_valid=False,
        baseline_note=(
            "A project with no `hardware/` directory fails `check-model` by construction: the layer is "
            "mandatory and `hardware.layer-absent` is exactly that finding. The vector is a `discover`, "
            "which reads and never stages, so no pass validates the baseline — the invalidity IS the "
            "state the exchange is written to describe."
        ),
    ),
    "read-data-types-layer": Seed(
        reason=(
            "The expected response is the layer's whole content — two elements — so the base's other "
            "eleven value types are removed and the value type it names is added. What stays is the two value "
            "types that rest on `float32_base`: the base's own `float32`, which `IExample` is typed by, and "
            "`VehicleSpeed_kph`. The base types stay too, in their own layer, which the read does not address. "
            "The vector's input pins `form: full`; the seed is what makes that full answer two elements rather "
            "than thirteen."
        ),
        edits=(
            *(
                SeedEdit(
                    path=f"data_types/implementation/{name}.yaml",
                    reason="`expected.response.value` names only float32_base, float32 and VehicleSpeed_kph.",
                )
                for name in UNNAMED_DATA_TYPES
            ),
            SeedEdit(
                path="interfaces/IDiagnosticService.yaml",
                reason=(
                    "It references uint16 and uint8 argument types; removing both above would leave a "
                    "dangling data-type reference, so the interface goes with it and the baseline stays valid."
                ),
            ),
            SeedEdit(
                path="data_types/implementation/VehicleSpeed_kph.yaml",
                document=VEHICLE_SPEED_KPH,
                reason="`context.existing_elements` states implementation_types/VehicleSpeed_kph.",
            ),
        ),
    ),
    "read-data-types-layer-filtered": Seed(
        reason=(
            "The base's twelve base types ARE the vector's subject: the slice is two of them, and the figure the "
            "description quotes is the ratio between the filtered response and the whole `base_types` layer's. Its "
            "sibling `read-data-types-layer` removes value types because it states the `implementation_types` layer's "
            "whole content; this one must not remove a base type, or the filter would be selecting from a set the base "
            "does not have."
        ),
    ),
    "read-data-types-layer-paged": Seed(
        reason=(
            "The base's twelve base types ARE the vector's subject, exactly as they are its filtered "
            "sibling's: `page.total` is 12, the window continues past `float64_base`, and the ordering claim "
            "the description makes (`int8_base` after `int64_base`, the readers' ordinal identity sort) is a "
            "claim about that set of names. Removing any of them would move the total, the window and the "
            "order at once."
        ),
    ),
    "read-swc-element": Seed(
        reason="ExampleSWC, IExample and RAM0 are all in the base.",
    ),
    "read-several-addresses": Seed(
        reason=(
            "ExampleSWC and IExample are in the base, and no component named Logger is: the batch's middle address "
            "is the miss answered beside the two reads that succeed."
        ),
    ),
    "read-model-map": Seed(
        reason="The bare base: every layer holds at most twelve elements, so the map lists every one of them.",
    ),
    "find-names": Seed(
        reason=(
            "The bare base: the three names are resolved against its two components, the members of Root, "
            "the connector, the sequence and IExample, so the candidates and their order are the base's."
        ),
    ),
    "find-names-many": Seed(
        reason=(
            "The bare base, as `find-names` reads it: the nine names are resolved against its components, the "
            "members of Root, the interfaces, the hardware, the task and the sequence, so each name's one "
            "candidate and its `more` are the base's."
        ),
    ),
    "find-text": Seed(
        reason=(
            "The base holds one requirement. The seed adds the two a text search must tell apart -- one "
            "whose text holds both words of the phrase, its source document named, and one holding only "
            "`example` -- so the answer shows two requirements in id order, the words each matched, and no "
            "`document`."
        ),
        edits=(
            SeedEdit(
                path="requirements/REQ_EXAMPLE_002.yaml",
                document=requirement_document()
                | {
                    "id": "REQ_EXAMPLE_002",
                    "title": "Example functionality monitoring",
                    "description": "The system shall monitor the example functionality.",
                    "document": "specs/example/system-requirements.reqif",
                },
                reason="`context.existing_elements` states requirements/REQ_EXAMPLE_002, the second match.",
            ),
            SeedEdit(
                path="requirements/REQ_EXAMPLE_003.yaml",
                document=requirement_document()
                | {
                    "id": "REQ_EXAMPLE_003",
                    "title": "Diagnostic data retention",
                    "description": "The system shall keep the example diagnostic data.",
                },
                reason="`context.existing_elements` states requirements/REQ_EXAMPLE_003, holding `example` alone.",
            ),
        ),
    ),
    "find-for-requirement": Seed(
        reason=(
            "The base's one requirement is linked from both components, so its ranking has no place left. "
            "The seed adds a requirement whose text names the consumer's input port and data value, linked "
            "already from the interface at its current version -- so the answer shows the trace search's two "
            "places in its own order, a component's port, its runnable and the component itself as rows with "
            "their bands and shared terms, and the interface among the existing links, out of the rows."
        ),
        edits=(
            SeedEdit(
                path="requirements/REQ_EXAMPLE_002.yaml",
                document=requirement_document()
                | {
                    "id": "REQ_EXAMPLE_002",
                    "title": "Consumer data reception",
                    "description": "The consumer shall receive the example data value through its input port.",
                },
                reason="`context.existing_elements` states requirements/REQ_EXAMPLE_002, the requirement ranked.",
            ),
            SeedEdit(
                path="interfaces/IExample.yaml",
                document={
                    "name": "IExample",
                    "kind": "sender_receiver",
                    "data_elements": [{"name": "value", "implementation_type": "float32"}],
                    "satisfies": ["REQ_EXAMPLE_002@1"],
                },
                reason="`context.summary` states the interface's link at the current version: an existing link.",
            ),
        ),
    ),
    "find-for-requirement-existing-links-bounded": Seed(
        reason=(
            "The `find-for-requirement` seed's requirement, linked from twenty interfaces at its current version: "
            "past the sixteen links an answer lists, so it carries the first sixteen in the address order, "
            "`existing_links_more` counting the four left out and `existing_links_read`, the read that pages "
            "every link. Each added interface is the base's `IExample` shape under another name, used by no port."
        ),
        edits=(
            SeedEdit(
                path="requirements/REQ_EXAMPLE_002.yaml",
                document=requirement_document()
                | {
                    "id": "REQ_EXAMPLE_002",
                    "title": "Consumer data reception",
                    "description": "The consumer shall receive the example data value through its input port.",
                },
                reason="`context.existing_elements` states requirements/REQ_EXAMPLE_002, the requirement asked about.",
            ),
            *(
                SeedEdit(
                    path=f"interfaces/{name}.yaml",
                    document={
                        "name": name,
                        "kind": "sender_receiver",
                        "data_elements": [{"name": "value", "implementation_type": "float32"}],
                        "satisfies": ["REQ_EXAMPLE_002@1"],
                    },
                    reason=f"`context.existing_elements` states interfaces/{name}, one of the twenty links.",
                )
                for name in ("IExample", *(f"ILink{index:02d}" for index in range(1, 20)))
            ),
        ),
    ),
    "read-swc-ports-count-where": Seed(
        reason="The bare base: ExampleSWC's pOut is its one provide port, so the count is 1.",
    ),
    "remove-swc-with-dependents": Seed(
        reason=(
            "The bare base: ExampleConsumerSWC's four referrers -- the connector, Root's member, Task_10ms's "
            "entry and the one step of task10ms_consumer_cycle -- are the base's own, so the server's rows are."
        ),
    ),
    "update-requirement-version-confirming-links": Seed(
        reason=(
            "The base links `REQ_EXAMPLE_001@1` from both components' own `satisfies`. The seed adds the cases "
            "the confirmation must tell apart: a port's bare link (`rIn`, rewritten like a stated one), an "
            "interface whose list already holds the new version beside the old (only the `remove`), and a "
            "second requirement deriving from the first (a `derived_from` member, left alone)."
        ),
        baseline_valid=False,
        baseline_note=(
            "Since contract `12.5.0` the interface's `@1` beside its `@2` is a `trace.duplicate-link`, so the "
            "baseline fails `check-model`; the confirmation's one `remove` is exactly the repair, and pass D "
            "judges the staged result, which holds the requirement once. The rest are warnings."
        ),
        edits=(
            SeedEdit(
                path="swc/example/ExampleConsumerSWC.yaml",
                document={
                    "name": "ExampleConsumerSWC",
                    "type": "application",
                    "description": "Example software component consuming data from ExampleSWC",
                    "ports": [
                        {
                            "name": "rIn",
                            "direction": "require",
                            "interface": "IExample",
                            "description": "Example input port requiring data",
                            "satisfies": ["REQ_EXAMPLE_001"],
                        }
                    ],
                    "runnables": [
                        {
                            "name": "ExampleConsumerRun",
                            "min_start_interval": 0.01,
                            "events": [{"type": "timing", "period": 0.01}],
                        }
                    ],
                    "memory": {"RAM0": 1536},
                    "handle_termination_and_restart": "no_support",
                    "satisfies": [EXAMPLE_LINK],
                },
                reason="`context.summary` states the port's bare link, a site the confirmation rewrites.",
            ),
            SeedEdit(
                path="interfaces/IExample.yaml",
                document={
                    "name": "IExample",
                    "kind": "sender_receiver",
                    "data_elements": [{"name": "value", "implementation_type": "float32"}],
                    "satisfies": [EXAMPLE_LINK, "REQ_EXAMPLE_001@2"],
                },
                reason="`context.summary` states the interface holding both versions: the remove alone.",
            ),
            SeedEdit(
                path="requirements/REQ_EXAMPLE_002.yaml",
                document=requirement_document()
                | {
                    "id": "REQ_EXAMPLE_002",
                    "title": "Example requirement derived from the first",
                    "description": "The system shall refine the example functionality.",
                    "derived_from": [EXAMPLE_LINK],
                },
                reason="`context.existing_elements` states requirements/REQ_EXAMPLE_002, the `derived_from` member.",
            ),
        ),
    ),
    "remove-and-create-satisfies-member": Seed(
        reason=(
            "The base's requirement at version 1 leaves no link to replace. The seed raises it to version 2, so "
            "both components' `REQ_EXAMPLE_001@1` need confirming (a warning, so the baseline stays valid) and "
            "the client replaces ExampleSWC's: one member removed and one created in the same `satisfies` list."
        ),
        edits=(
            SeedEdit(
                path="requirements/REQ_EXAMPLE_001.yaml",
                document=requirement_document() | {"version": 2},
                reason="`context.summary` states the requirement at version 2, the link at the old one.",
            ),
        ),
    ),
    "schema-violation-with-dependents-on-an-interface": Seed(
        reason="The bare base declares IDiagnosticService; the refusal reads nothing of it.",
    ),
    "create-swc-completed-with-mapping-set": Seed(
        reason=(
            "A physical type, an interface speaking it and the one mapping set that pairs it, none of which the base "
            "declares: the created component speaks Temp_C through ITemp and names no set, so pass D refuses it as "
            "`data-type.application-type-unmapped` and `complete: true` completes it with Thermal."
        ),
        edits=(
            SeedEdit(
                path="data_types/application/Temp_C.yaml",
                document={"name": "Temp_C", "kind": "application_type"},
                reason="`context.existing_elements` states application_types/Temp_C, the type the port speaks.",
            ),
            SeedEdit(
                path="interfaces/ITemp.yaml",
                document={
                    "name": "ITemp",
                    "kind": "sender_receiver",
                    "data_elements": [{"name": "t", "application_type": "Temp_C"}],
                },
                reason="`context.existing_elements` states interfaces/ITemp, the interface the created port names.",
            ),
            SeedEdit(
                path="data_types/mapping_sets/Thermal.yaml",
                document={"name": "Thermal", "maps": [{"application": "Temp_C", "implementation": "float32"}]},
                reason=(
                    "`context.existing_elements` states mapping_sets/Thermal: the one declared set that pairs Temp_C, "
                    "which makes the repair unique."
                ),
            ),
        ),
    ),
    "read-swc-port-interface-field": Seed(
        reason="ExampleSWC's pOut port is in the base.",
    ),
    "read-swc-layer-summary": Seed(
        reason=(
            "The base's `swc/` layer is exactly the two components the expected summary lists, and the "
            "vector's subject is the WIDTH of the answer rather than its content — so a seed that added "
            "or removed an element would change the figure the description quotes for no reason."
        ),
    ),
    "read-swc-ports-collection-summary": Seed(
        reason="ExampleSWC's pOut port is in the base, and it is the whole of the collection the vector reads.",
    ),
    "read-swc-ports-members-summary-omits-unset-interface": Seed(
        reason=(
            "The base's two declared ports, each naming `IExample`, beside one external component stub whose "
            "port names no interface and carries the importer's hint — the two sides of the summary's null "
            "convention in one answer: a set reference published, an unset one absent, the hint never."
        ),
        edits=(
            SeedEdit(
                path="swc/external/SupplierStub.yaml",
                document={
                    "name": "SupplierStub",
                    "type": "application",
                    "external": True,
                    "external_ref": "/Supplier/SupplierPlatforms/SupplierStub",
                    "external_dest": "APPLICATION-SW-COMPONENT-TYPE",
                    "ports": [{"name": "rSupplied", "direction": "require", "observed_interface": "IExample"}],
                    "satisfies": [EXAMPLE_LINK],
                },
                reason=(
                    "`context.existing_elements` states swc/SupplierStub: a stub's port is the one port the "
                    "contract lets name no interface, which is the unset reference the vector is about."
                ),
            ),
        ),
    ),
    "read-swc-where-description-absent": Seed(
        reason=(
            "The base's two components each carry a description, so the vector's two undescribed components are "
            'seeded beside them: one whose file omits the key (the schema default `""`) and one that states it '
            "empty — the two spellings of no description the clause must both answer."
        ),
        edits=(
            SeedEdit(
                path="swc/example/UndescribedSWC.yaml",
                document={
                    "name": "UndescribedSWC",
                    "type": "application",
                    "memory": {"RAM0": 512},
                    "handle_termination_and_restart": "no_support",
                    "satisfies": [EXAMPLE_LINK],
                },
                reason="`context.existing_elements` states swc/UndescribedSWC, whose file has no `description` key.",
            ),
            SeedEdit(
                path="swc/example/BlankDescriptionSWC.yaml",
                document={
                    "name": "BlankDescriptionSWC",
                    "type": "application",
                    "description": "",
                    "memory": {"RAM0": 512},
                    "handle_termination_and_restart": "no_support",
                    "satisfies": [EXAMPLE_LINK],
                },
                reason="`context.existing_elements` states swc/BlankDescriptionSWC, with an empty description.",
            ),
        ),
    ),
    "read-swc-ports-members-filtered": Seed(
        reason=(
            "The base's two components — each with one port, both on IExample — ARE the vector's "
            "subject: a member slice answers members from more than one element, and a seed that "
            "removed either component would leave it demonstrating nothing a collection address "
            "does not already answer."
        ),
    ),
    "read-swc-members-path-runnable-writes": Seed(
        reason=(
            "The base carries no runnable access, so a path below `runnables` would answer nothing. The seed "
            "writes the base's sender-receiver traffic down as accesses: three writes over two runnables of the "
            "provider, two reads of the consumer, one consumer behind a delegation and one data element typed by "
            "a mapped application type."
        ),
        edits=RUNNABLE_ACCESS_EDITS,
    ),
    "unknown-field-members-path-step": Seed(
        reason="The same seed: the path's first step resolves, and the refusal is the second step's alone.",
        edits=RUNNABLE_ACCESS_EDITS,
    ),
    "read-connectors-derived-connection-ends": Seed(
        reason=(
            "The same seed: its consumer stands in a composition one level below the root, behind two "
            "delegated boundary ports, so each connector's atomic requester end is reached through a "
            "delegation — the fact `connection_ends` computes and the base model, whose connectors join two "
            "atomic components directly, cannot show."
        ),
        edits=RUNNABLE_ACCESS_EDITS,
    ),
    "schema-violation-derived-at-wrong-set": Seed(
        reason=(
            "The same seed: the refusal depends on none of it, because a computed value's `at` is checked "
            "against the request before a row is computed — and on this seed the `swc` layer has elements, "
            "so the refusal is visibly not an empty answer."
        ),
        edits=RUNNABLE_ACCESS_EDITS,
    ),
    "read-swc-derived-effective-level": Seed(
        reason=(
            "The base's two components both derive `QM`: nothing allocates a level. The seed gives the vector "
            "the three ways a component's effective level is answered — `ExampleSWC` DECLARES D, "
            "`ExampleConsumerSWC` declares nothing and DERIVES B from the requirement allocated to it, and a "
            "third component, `UnratedSWC`, is allocated no level and is `QM`. The baseline stays valid: the "
            "declared D is above the allocated B, never below it, and `Task_10ms` runs the consumer alone."
        ),
        edits=(
            SeedEdit(
                path="swc/example/ExampleSWC.yaml",
                document={
                    "name": "ExampleSWC",
                    "type": "application",
                    "description": "Example software component for testing and demonstration",
                    "asil": "D",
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
                            "events": [{"type": "timing", "period": 0.01}],
                        }
                    ],
                    "memory": {"RAM0": 2048},
                    "handle_termination_and_restart": "no_support",
                    "satisfies": [EXAMPLE_LINK],
                },
                reason="`context.summary` states ExampleSWC declaring D: the declared half of the answer.",
            ),
            SeedEdit(
                path="swc/example/UnratedSWC.yaml",
                document={
                    "name": "UnratedSWC",
                    "type": "application",
                    "description": "A component no levelled requirement is allocated to",
                    "memory": {"RAM0": 512},
                    "handle_termination_and_restart": "no_support",
                    "satisfies": ["REQ_EXAMPLE_002@1"],
                },
                reason="`context.existing_elements` states swc/UnratedSWC, the `QM` row.",
            ),
            SeedEdit(
                path="requirements/REQ_EXAMPLE_001.yaml",
                document=requirement_document(asil="B"),
                reason=(
                    "`context.summary` states the requirement allocating B. Without it the consumer derives "
                    "`QM` and the vector shows no derived level."
                ),
            ),
            SeedEdit(
                path="requirements/REQ_EXAMPLE_002.yaml",
                document=requirement_document()
                | {
                    "id": "REQ_EXAMPLE_002",
                    "title": "Example requirement for UnratedSWC",
                    "description": "The system shall provide unrated functionality via UnratedSWC.",
                },
                reason="UnratedSWC satisfies it, which keeps the component clear of the warning; no level here.",
            ),
        ),
    ),
    "read-requirements-derived-realised-by": Seed(
        reason=(
            "The base links `REQ_EXAMPLE_001` from both components' own `satisfies`, which shows one kind of "
            "site. The seed adds the two others a reader must tell apart -- a link on a port (`rIn`, the "
            "member) stated as a bare id (`stated: null`) and one on an interface -- and a second "
            "requirement nothing names, which has no row. Warnings only, so the baseline stays valid."
        ),
        edits=(
            SeedEdit(
                path="swc/example/ExampleConsumerSWC.yaml",
                document={
                    "name": "ExampleConsumerSWC",
                    "type": "application",
                    "description": "Example software component consuming data from ExampleSWC",
                    "ports": [
                        {
                            "name": "rIn",
                            "direction": "require",
                            "interface": "IExample",
                            "description": "Example input port requiring data",
                            "satisfies": ["REQ_EXAMPLE_001"],
                        }
                    ],
                    "runnables": [
                        {
                            "name": "ExampleConsumerRun",
                            "min_start_interval": 0.01,
                            "events": [{"type": "timing", "period": 0.01}],
                        }
                    ],
                    "memory": {"RAM0": 1536},
                    "handle_termination_and_restart": "no_support",
                    "satisfies": [EXAMPLE_LINK],
                },
                reason="`context.summary` states the port's bare link: the member and the unstated version.",
            ),
            SeedEdit(
                path="interfaces/IExample.yaml",
                document={
                    "name": "IExample",
                    "kind": "sender_receiver",
                    "data_elements": [{"name": "value", "implementation_type": "float32"}],
                    "satisfies": [EXAMPLE_LINK],
                },
                reason="`context.summary` states the interface's link: a site of the `interfaces` layer.",
            ),
            SeedEdit(
                path="requirements/REQ_EXAMPLE_002.yaml",
                document=requirement_document()
                | {
                    "id": "REQ_EXAMPLE_002",
                    "title": "Example requirement nothing realises",
                    "description": "The system shall provide functionality no element realises yet.",
                },
                reason="`context.existing_elements` states requirements/REQ_EXAMPLE_002, the requirement with no row.",
            ),
        ),
    ),
    "read-swc-derived-partitions": Seed(
        reason=(
            "The base runs one component in its one partition, so `partitions` would show a single row. The "
            "seed adds a second core with a partition and a task running `ExampleSWC` there, and a component "
            "no task runs, so the answer shows one partition per placed component, each on its core, and no "
            "row for the unplaced one."
        ),
        edits=PARTITIONED_EDITS,
    ),
    "read-connectors-derived-crossing-ends": Seed(
        reason=(
            "The same seed as `read-swc-derived-partitions`: with `ExampleSWC` in `PARTITION1` and its "
            "consumer in `PARTITION0`, the base's one connector crosses a partition, which the base, running "
            "the provider in no task, cannot show."
        ),
        edits=PARTITIONED_EDITS,
    ),
    "read-swc-writes-joined-to-readers": Seed(
        reason=(
            "The same seed: its three writes each reach one connector, and each connector's requester end — "
            "reached through the group's delegation — reads the same data element, so the join's two entries "
            "both match and the answer is the sender-receiver table, one row per write."
        ),
        edits=RUNNABLE_ACCESS_EDITS,
    ),
    "read-swc-ports-unconnected-of-one-element": Seed(
        reason=(
            "The base connects every port it declares, so `unconnected` would answer no row. The seed gives two "
            "components a port that nothing connects -- `ExampleSWC` its `rSpare`, and a third component, "
            "`UnplacedSWC`, its `rIdle` -- so the join on `element` to `ExampleSWC`'s one row is what keeps "
            "`UnplacedSWC`'s port out of the answer. Both are require ports on `IExample`, the base's own "
            "interface, and the third component satisfies the base's requirement, so the baseline stays valid."
        ),
        edits=(
            SeedEdit(
                path="swc/example/ExampleSWC.yaml",
                document=example_swc([{"type": "timing", "period": 0.01}])
                | {
                    "ports": [
                        *example_swc(())["ports"],
                        {
                            "name": "rSpare",
                            "direction": "require",
                            "interface": "IExample",
                            "description": "A spare input that nothing connects",
                        },
                    ]
                },
                reason="`context.summary` states ExampleSWC's port rSpare, the one row of the answer.",
            ),
            SeedEdit(
                path="swc/example/UnplacedSWC.yaml",
                document={
                    "name": "UnplacedSWC",
                    "type": "application",
                    "description": "A component whose one port nothing connects",
                    "ports": [
                        {
                            "name": "rIdle",
                            "direction": "require",
                            "interface": "IExample",
                            "description": "An input that nothing connects",
                        }
                    ],
                    "memory": {"RAM0": 512},
                    "handle_termination_and_restart": "no_support",
                    "satisfies": [EXAMPLE_LINK],
                },
                reason=(
                    "`context.existing_elements` states swc/UnplacedSWC, the second component with an unconnected "
                    "port, which the join drops."
                ),
            ),
        ),
    ),
    "schema-violation-join-path-outside-row": Seed(
        reason=(
            "The base, whose components carry no runnable access: the outer member path answers no row, so the "
            "refusal is visibly decided from the declared row shape and never from the rows."
        ),
    ),
    "schema-violation-join-without-index-form": Seed(
        reason="The base: the envelope refuses the request before the model is consulted.",
    ),
    "schema-violation-join-over-max-entries": Seed(
        reason=(
            "The base: the envelope refuses a ninth join entry before the model is consulted, so any seed "
            "carries it; its eight-entry twin is answered on the same model."
        ),
    ),
    "read-layer-full-over-budget": Seed(
        reason=(
            "The one seed whose subject is SIZE. `examples/basic` is two small components, so a `full` "
            "read of its `swc` layer is 1 978 WIRE bytes — the unit the budget is stated in, as "
            "`editing_vector_seed_documents.WIDE_SWC_PORTS` quotes its own figures in — and fits under any "
            "budget; the vector needs a layer "
            "that does not fit, and one wide component states that in one file rather than in fifty. "
            "The requirement is rewritten with a third link because the consistency check demands an "
            "incoming link for every SWC and this baseline must be VALID: the refusal the vector pins "
            "is about the response, not about the model."
        ),
        edits=WIDE_SWC_EDITS,
    ),
    "read-swc-ports-join-over-budget": Seed(
        reason=(
            "The same wide seed, read for another reason: WideSWC's 800 ports joined with themselves on "
            "their component are 640 000 combined rows, a product no page could bring under the budget, and "
            "the seed states it in one file. The refusal is decided from the join's buckets before a combined "
            "row is built, so the vector costs what a read of the two sides costs."
        ),
        edits=WIDE_SWC_EDITS,
    ),
    "create-data-type-alias": Seed(
        reason="float32_base is in the base and VehicleSpeed_kph is what the change set creates.",
    ),
    "create-server-runnable-with-operation-events": Seed(
        reason=(
            "ExampleSWC and IDiagnosticService are in the base, and IDiagnosticService's ReadDtc and ClearDtc "
            "share one signature, so one runnable serving both leaves check-model with nothing to report."
        ),
    ),
    "create-variable-and-its-accesses": Seed(
        reason=(
            "ExampleSWC, its runnable ExampleRun and the uint8 implementation type are in the base, and the base "
            "declares no variable, so the change set creates the variable both accesses name."
        ),
    ),
    "create-exclusive-area-and-its-entries": Seed(
        reason=(
            "ExampleSWC and its runnable ExampleRun are in the base, and the base declares no exclusive area, so "
            "the change set creates the area both entries name."
        ),
    ),
    "create-data-received-event": Seed(
        reason=(
            "ExampleConsumerSWC, its require port rIn on IExample and its runnable ExampleConsumerRun are in the "
            "base, and IExample declares the element value, so the change set needs nothing else."
        ),
    ),
    "create-asynchronous-call-and-its-call-returned-event": Seed(
        reason=(
            "ExampleConsumerSWC, its runnable ExampleConsumerRun and IDiagnosticService, which declares ReadDtc, are "
            "in the base, and the manifest states no arxml_version (4.2.2); the change set creates the port, the "
            "asynchronous call and the call_returned event that is its one result point, so it needs nothing else."
        ),
    ),
    "create-swc-with-ports-and-runnables": Seed(
        reason=(
            "SpeedSensorSWC must be ABSENT (the change set creates it) while the interface it binds and "
            "the RAM0 memory it budgets against must be present. Since contract `11.0.0` the link that keeps "
            "the created SWC free of check rule 1's warning is the `satisfies` entry of its own `create` "
            "payload, so the baseline no longer has to name a component it does not hold, and it is valid."
        ),
        edits=(
            SeedEdit(
                path="interfaces/IVehicleSpeed.yaml",
                document=IVEHICLE_SPEED_SEEDED,
                reason="`context.existing_elements` states interfaces/IVehicleSpeed.",
            ),
        ),
    ),
    "create-connector-between-compatible-interfaces": Seed(
        reason=(
            "The bare base, and deliberately so. ExampleSWC, ExampleConsumerSWC, float32 and uint8 are the "
            "base's own, and the two interfaces the connector joins are created BY the change set — which is "
            "what lets a connector between two DIFFERENT interfaces be stated without seeding a model the base "
            "does not have. Neither IStatusWide nor IStatusNarrow may exist beforehand, and neither does."
        ),
    ),
    "create-interface-ports-and-connector": Seed(
        reason=(
            "SpeedSensorSWC, ExampleConsumerSWC, VehicleSpeed_kph and bool must be present while "
            "IVehicleSpeed — the element the change set creates — must not be."
        ),
        edits=(
            SeedEdit(
                path="data_types/implementation/VehicleSpeed_kph.yaml",
                document=VEHICLE_SPEED_KPH,
                reason="`context.existing_elements` states implementation_types/VehicleSpeed_kph.",
            ),
            SeedEdit(
                path="swc/sensors/SpeedSensorSWC.yaml",
                document={
                    "name": "SpeedSensorSWC",
                    "type": "application",
                    "description": "Reads the wheel speed sensors and publishes the vehicle speed",
                    "memory": {"RAM0": 1024},
                    "handle_termination_and_restart": "no_support",
                    "satisfies": [EXAMPLE_LINK],
                },
                reason=(
                    "`context.existing_elements` states swc/SpeedSensorSWC. Its `memory` entry is "
                    "check_resource_budgets': every SWC must declare a budget for every declared memory."
                ),
            ),
            SeedEdit(
                path="compositions/Root.yaml",
                document=root_composition_document(["ExampleSWC", "ExampleConsumerSWC", "SpeedSensorSWC"]),
                reason=(
                    "`rule:composition.connector-endpoint-not-a-member`: the connector the "
                    "change set creates names SpeedSensorSWC, and a connector's endpoint must name a type "
                    "its composition places. The base root places the two components the base declares; the "
                    "seeded third one has to join them, exactly as it joins the requirement above."
                ),
            ),
        ),
    ),
    "create-task-and-sequence": Seed(
        reason="ExampleSWC's ExampleRun, Task_10ms and CORE0 are all in the base.",
    ),
    "update-runnable-event-and-memory-entry": Seed(
        reason="ExampleRun and RAM0 are in the base, with the 10 ms event the change set retires.",
    ),
    "update-memory-accessible-and-threshold": Seed(
        reason=(
            "The change set widens `RAM0.accessible` to a second core and raises its threshold, so the "
            "core it names has to be declared: `CORE1` is seeded and the base's `CORE0` is already there."
        ),
        edits=(
            SeedEdit(
                path="hardware/CORE1.yaml",
                document=CORE1_SEEDED,
                reason=(
                    "`context.existing_elements` states hardware/CORE1, and `hardware.accessible-undeclared-core` "
                    "would refuse the staged result if the name resolved to nothing."
                ),
            ),
        ),
    ),
    "update-requirement-and-swc-asil": Seed(
        reason=(
            "The base is exactly the state the vector states and no overlay is needed: `REQ_EXAMPLE_001` "
            "links both components, and NOTHING in the base declares an `asil` — the field has no default, "
            "so a project that has never allocated a level carries no key at all and both "
            "`before` values in the expected delta are the real prior state rather than a seeded one. The "
            "accepted outcome depends on the second component too: `ExampleConsumerSWC` declares nothing "
            "and DERIVES the requirement's D, which is why the change set that levels only `ExampleSWC` "
            "leaves a valid model."
        ),
    ),
    # --- the level on the information, and the two arguments ---
    "update-data-element-asil": Seed(
        reason=(
            "`REQ_EXAMPLE_001` must already carry `asil: D`, and that is the whole overlay. Rating the "
            "element on the BARE base would put it above both components, which derive `QM` there, and "
            "`safety.provider-below-element` would refuse the very change set this vector exists to "
            "accept. With the requirement allocated, both components derive D, the element is rated D, "
            "and neither port rule has anything to compare that is not equal."
        ),
        edits=(
            SeedEdit(
                path="requirements/REQ_EXAMPLE_001.yaml",
                document=requirement_document(asil="D"),
                reason=(
                    "`context.summary` states both components as deriving D. Without it both derive `QM`, "
                    "the D-rated element is above its own producer, and the accepted vector becomes a "
                    "refusal."
                ),
            ),
        ),
    ),
    "create-port-measure": Seed(
        reason=(
            "The finding this change set ANSWERS has to already stand, so the baseline is deliberately "
            "one that `check-model` reports: the requirement allocates D to both components and the "
            "element is rated A, which puts the consumer above what it takes with no measure declared. "
            "That is not a fixture defect — it is the state an architect is in when they write the "
            "argument, and the point of the exemption is that the model gets there before the argument "
            "does. Pass D judges the STAGED result, which is clean."
        ),
        edits=(
            SeedEdit(
                path="requirements/REQ_EXAMPLE_001.yaml",
                document=requirement_document(asil="D"),
                reason=(
                    "Both components must derive D, or the consumer is not above anything and "
                    "there is no finding to answer."
                ),
            ),
            SeedEdit(
                path="interfaces/IExample.yaml",
                document={
                    "name": "IExample",
                    "kind": "sender_receiver",
                    "data_elements": [{"name": "value", "implementation_type": "float32", "asil": "A"}],
                },
                reason=(
                    "The element must be rated BELOW the consumer. `A` and not `QM`, because a rated "
                    "element and an unrated one are different states: an unrated element is compared "
                    "against nothing at all and would produce no finding either."
                ),
            ),
        ),
        baseline_valid=False,
        baseline_note=(
            "The baseline carries exactly one `safety.consumer-above-element` finding, by construction: "
            "the consumer is at D and takes an A-rated element through `rIn` with no measure. A vector "
            "about an exemption cannot have a clean baseline — there would be nothing to exempt — and "
            "pass D validates the staged result, which the change set makes clean."
        ),
    ),
    "move-task-entry-stating-its-uuid": Seed(
        reason="`Task_10ms` is in the base; the entry to move needs a second task that maps it.",
        edits=(
            SeedEdit(
                path="tasks/Task_10ms_B.yaml",
                document={
                    "name": "Task_10ms_B",
                    "period": 0.01,
                    "priority": 4,
                    "partition": "PARTITION0",
                    "wcet": "200us",
                    "description": "Second 10 ms task",
                    "runnables": [
                        {"swc": "ExampleSWC", "runnable": "ExampleRun", "uuid": "6f1d2c3b-8a4e-4b7f-9c0d-2e5a7b9c1d3f"}
                    ],
                    "uuid": "0b7e4a19-3c5d-4e2f-8a6b-1d9c7e5f3a20",
                },
                reason=(
                    "`context.existing_elements` states tasks/Task_10ms_B, whose one entry is the one that moves; "
                    "its period equals `Task_10ms`'s, so `ExampleRun`'s 10 ms timing event stays a multiple of either, "
                    "and it declares a `wcet` because a task on `CORE0` owes one."
                ),
            ),
        ),
    ),
    "update-task-coexistence": Seed(
        reason=(
            "Two things the base does not have: a task that runs BOTH components, and two distinct "
            "effective levels among them. `Task_10ms` runs only `ExampleConsumerRun`, so a mixed task "
            "needs the second runnable mapped; and `ExampleSWC` declares D while `ExampleConsumerSWC` "
            "declares nothing under a requirement that allocates nothing, so it derives `QM` — the pair "
            "`{D, QM}` the rule reports. The requirement is left unallocated deliberately: allocating "
            "one would either level both components or put `ExampleSWC` below it, and the vector would "
            "then be about `safety.component-below-requirements` instead."
        ),
        edits=(
            SeedEdit(
                path="swc/example/ExampleSWC.yaml",
                document=example_swc(({"type": "timing", "period": 0.01},)) | {"asil": "D"},
                reason=(
                    "One of the two levels the task mixes. Declared rather than derived, because "
                    "nothing allocates one here."
                ),
            ),
            SeedEdit(
                path="tasks/Task_10ms.yaml",
                document=TASK_10MS_BOTH_RUNNABLES,
                reason=(
                    "The base task runs one runnable, so its components are one component and its levels "
                    "one level. A task cannot mix what it does not run."
                ),
            ),
        ),
        baseline_valid=False,
        baseline_note=(
            "The baseline carries exactly one `safety.task-mixed-asil` finding: `Task_10ms` runs "
            "components at D and at `QM` and declares no argument. Like `create-port-measure` above, a "
            "vector about an exemption needs the finding to already stand."
        ),
    ),
    "consistency-violation-provider-below-element": Seed(
        reason=(
            "None: the bare base IS the state this vector states. Nothing in it declares an `asil`, so "
            "`ExampleSWC` derives `QM`, and rating the element it provides at D is enough to refuse. "
            "That the seed is empty is the point worth recording — a DERIVED `QM` producing a rated "
            "element is a finding, and no overlay is needed to reach it."
        ),
    ),
    "consistency-violation-consumer-above-element": Seed(
        reason=(
            "`REQ_EXAMPLE_001` at `asil: D`, exactly as `update-data-element-asil` needs it and for the "
            "mirror reason: both components must derive D so that rating the element at A puts the "
            "CONSUMER above it. On the bare base both derive `QM`, an A-rated element is above them, "
            "and the finding would be the provider's instead."
        ),
        edits=(
            SeedEdit(
                path="requirements/REQ_EXAMPLE_001.yaml",
                document=requirement_document(asil="D"),
                reason="Both components derive D; without it the vector refuses under the other rule.",
            ),
        ),
    ),
    "consistency-violation-task-mixed-asil": Seed(
        reason=(
            "Only the task. Both components derive `QM` on the bare base, so a task running both is "
            "homogeneous and the BASELINE is valid — which is what makes this a vector about a result "
            "the change set creates rather than one it inherits. The change set then declares one "
            "component at D and the task carries two levels."
        ),
        edits=(
            SeedEdit(
                path="tasks/Task_10ms.yaml",
                document=TASK_10MS_BOTH_RUNNABLES,
                reason="A task cannot mix levels among components it does not run.",
            ),
        ),
    ),
    "consistency-violation-measure-unknown-element": Seed(
        reason=(
            "None: the bare base IS the state. `IExample` declares one element, `value`, and the change "
            "set names `valu`. Nothing about the LEVELS matters here — the rule is about a key the "
            "interface does not declare, and it fires whether or not anything is rated."
        ),
    ),
    "consistency-violation-component-below-requirements": Seed(
        reason=(
            "`REQ_EXAMPLE_001` must already carry `asil: D` — that is the whole difference from the "
            "example vector above, whose fixture is the bare base. With the requirement allocated and "
            "neither component declaring a level, both DERIVE D and the baseline is valid; the change set "
            "declares `ExampleSWC` at B and `safety.component-below-requirements` refuses the result. "
            "Seeding the component instead would make the BASELINE the violation, which is a different "
            "vector: pass D judges the assembled result, and this one is about a result the change set "
            "creates."
        ),
        edits=(
            SeedEdit(
                path="requirements/REQ_EXAMPLE_001.yaml",
                document=requirement_document(asil="D"),
                reason=(
                    "`context.summary` states the requirement as already allocated at ASIL D. Without it "
                    "no requirement is above the component's declared B, `check_component_asil` finds "
                    "nothing, and the change set this vector exists to refuse is accepted."
                ),
            ),
        ),
    ),
    # --- the level the hardware is declared able to host ---
    "update-core-asil-capability": Seed(
        reason=(
            "A model that has ADOPTED a capability and reports nothing — the one kind of baseline on which a "
            "capability change set can be observed committing at all. `REQ_EXAMPLE_001` allocates B, so both "
            "components derive B; `PARTITION0` is rated B and `CORE0` declares `asil_capability: B`, so the "
            "partition `Task_10ms` runs in sits on a core declared able to host it: equal, and silent. The change "
            "set raises the capability to D. No finding stands for it to close, and it is asked about anyway: a "
            "raise is an ACT, which asks by its nature, exactly as raising a threshold does whether or not anything "
            "is over budget today."
        ),
        edits=(
            SeedEdit(
                path="requirements/REQ_EXAMPLE_001.yaml",
                document=requirement_document(asil="B"),
                reason=(
                    "`context.summary` states both components as deriving B. Without an allocation both derive "
                    "`QM`, and the vector would be about a core no rated component runs on."
                ),
            ),
            SeedEdit(
                path="hardware/CORE0.yaml",
                document=CORE0_BASE | {"asil_capability": "B"},
                reason=(
                    "`context.existing_elements` states hardware/CORE0 carrying a capability — the `before` of the "
                    "expected delta. Equal to the components' level, so the baseline is clean."
                ),
            ),
            SeedEdit(
                path="hardware/PARTITION0.yaml",
                document=PARTITION0_BASE | {"asil": "B"},
                reason=(
                    "`context.summary` states the partition rated B (contract `9.0.0`: the partition carries the "
                    "level the core is compared with). Unrated, it is compared against nothing, and lowering the "
                    "capability to A — the move pass D refuses — would commit unasked."
                ),
            ),
        ),
    ),
    "consistency-violation-partition-on-unqualified-core": Seed(
        reason=(
            "A core the partition can move to that is declared but rated `QM`, and a partition rated above it. "
            "`PARTITION0` is seeded at `asil: B` on the unrated `CORE0`, so the baseline is valid; `CORE1` is "
            "seeded at `QM`, and `RAM0` admits it, so that moving `PARTITION0` there creates the placement finding "
            "and nothing else. The successor (contract `9.0.0`) of the retired "
            "`consistency-violation-task-on-unqualified-core`, which moved the task."
        ),
        edits=(
            SeedEdit(
                path="hardware/PARTITION0.yaml",
                document=PARTITION0_BASE | {"asil": "B", "coexistence": PARTITION0_ARGUMENT},
                reason=(
                    "`context.summary` states the partition rated B. Unrated, it is compared against nothing, and "
                    "the change set this vector refuses is accepted. Its `coexistence` argument answers "
                    "`safety.component-below-partition` for `ExampleConsumerSWC`, whose derived `QM` is below the "
                    "partition's `B`: without it the baseline is not valid and the move would "
                    "not be the vector's one finding."
                ),
            ),
            SeedEdit(
                path="hardware/CORE1.yaml",
                document=CORE1_SEEDED | {"asil_capability": "QM"},
                reason=(
                    "`context.existing_elements` states hardware/CORE1. Declared — so the reference resolves and "
                    "`hardware.partition-undeclared-core` is not what refuses — and rated `QM`, which hosts no ASIL."
                ),
            ),
            SeedEdit(
                path="hardware/RAM0.yaml",
                document=RAM0_ADMITTING_CORE1,
                reason=(
                    "`ExampleConsumerSWC` budgets `RAM0`, so without `CORE1` in `accessible` the move would ALSO be "
                    "`hardware.unreachable-memory` — `consistency-violation-unreachable-memory.json`'s vector — and "
                    "this one would name two findings where it is about one."
                ),
            ),
        ),
    ),
    # --- the partition's level and argument, decided by comparison ---
    "update-partition-asil-lowered": Seed(
        reason=(
            "A rated partition with an argument over the components it runs, so that lowering its level leaves a "
            "clean model and the vector is about the act alone. Nothing in the base declares a level, so both "
            "components derive `QM`; `PARTITION0` is rated B, which puts `ExampleConsumerSWC` below it, and its "
            "`coexistence` answers that. `CORE0` and `RAM0` stay unrated, so nothing compares the partition's level "
            "with them."
        ),
        edits=(
            SeedEdit(
                path="hardware/PARTITION0.yaml",
                document=PARTITION0_BASE | {"asil": "B", "coexistence": PARTITION0_ARGUMENT},
                reason=(
                    "`context.summary` states the partition rated B and argued. Without the argument the derived-`QM` "
                    "consumer below it is `safety.component-below-partition` and the baseline is not valid."
                ),
            ),
        ),
    ),
    "update-partition-asil-raised": Seed(
        reason=(
            "The same shape one level lower: `PARTITION0` rated A and argued over the two `QM` components. The change "
            "set raises it to B, which refuses more and is not asked about — the non-weakening direction, with the "
            "named limit that a raise can close `safety.component-above-partition` where the core and the memories "
            "are unrated."
        ),
        edits=(
            SeedEdit(
                path="hardware/PARTITION0.yaml",
                document=PARTITION0_BASE | {"asil": "A", "coexistence": PARTITION0_ARGUMENT},
                reason=(
                    "`context.summary` states the partition rated A and argued; the argument keeps the derived-`QM` "
                    "consumer below it from being a finding on either side of the raise."
                ),
            ),
        ),
    ),
    "update-partition-coexistence": Seed(
        reason=(
            "A rated partition running a component below its level and declaring no argument: `PARTITION0` at B over "
            "`ExampleConsumerSWC`, which derives `QM` because nothing allocates a level. The baseline therefore "
            "already carries one `safety.component-below-partition` finding, and the change set writes the argument "
            "that answers it."
        ),
        edits=(
            SeedEdit(
                path="hardware/PARTITION0.yaml",
                document=PARTITION0_BASE | {"asil": "B"},
                reason="`context.summary` states the partition rated B with no argument.",
            ),
        ),
        baseline_valid=False,
        baseline_note=(
            "The baseline carries exactly one `safety.component-below-partition` finding: `PARTITION0` is rated B "
            "and runs the derived-`QM` `ExampleConsumerSWC` with no argument. Like `update-task-coexistence`, a "
            "vector about an exemption needs the finding to already stand."
        ),
    ),
    "create-partition-carrying-coexistence": Seed(
        reason=(
            "A task already mixed and argued in an unrated partition: `ExampleSWC` declares D, `ExampleConsumerSWC` "
            "derives `QM`, `Task_10ms` runs both and carries its own execution-time argument, and `PARTITION0` is "
            "unrated, so the baseline reports nothing. The change set creates a rated partition ALREADY carrying a "
            "memory-mixing argument and moves the task into it — the shape no address arm reads, which the "
            "comparison decides."
        ),
        edits=(
            SeedEdit(
                path="swc/example/ExampleSWC.yaml",
                document=example_swc(({"type": "timing", "period": 0.01},)) | {"asil": "D"},
                reason="One of the two levels the task runs; declared, because nothing allocates one.",
            ),
            SeedEdit(
                path="tasks/Task_10ms.yaml",
                document=TASK_10MS_BOTH_RUNNABLES | {"coexistence": TASK_10MS_ARGUMENT},
                reason=(
                    "A task cannot mix what it does not run, and the base task runs one runnable; its argument "
                    "answers `safety.task-mixed-asil`, which is the TASK's rule and is not what this vector is about."
                ),
            ),
        ),
    ),
    "update-task-into-argued-partition": Seed(
        reason=(
            "The going-live shape: an argued, rated partition that runs nothing, and a mixed task beside it. "
            "`PARTITION1` is rated D on `CORE0` with an argument and is empty, so the argument answers nothing; "
            "`Task_10ms` runs `ExampleSWC` (D) and `ExampleConsumerSWC` (derived `QM`) in the unrated `PARTITION0`, "
            "with its own argument. The change set moves the task into `PARTITION1`, which makes the standing "
            "argument answer a finding without a single edit to the argument."
        ),
        edits=(
            SeedEdit(
                path="swc/example/ExampleSWC.yaml",
                document=example_swc(({"type": "timing", "period": 0.01},)) | {"asil": "D"},
                reason="One of the two levels the task runs; declared, because nothing allocates one.",
            ),
            SeedEdit(
                path="tasks/Task_10ms.yaml",
                document=TASK_10MS_BOTH_RUNNABLES | {"coexistence": TASK_10MS_ARGUMENT},
                reason=(
                    "A task cannot mix what it does not run; its argument answers `safety.task-mixed-asil`, the task's "
                    "rule, so the baseline is valid."
                ),
            ),
            SeedEdit(
                path="hardware/PARTITION1.yaml",
                document={
                    "name": "PARTITION1",
                    "kind": "partition",
                    "core": "CORE0",
                    "asil": "D",
                    "coexistence": PARTITION1_ARGUMENT,
                    "description": "A second partition on CORE0, rated D and argued, running nothing yet.",
                },
                reason=(
                    "`context.existing_elements` states hardware/PARTITION1. Rated D, so the task's D component is not "
                    "above it, and argued, so the derived-`QM` one is not a finding once it arrives."
                ),
            ),
        ),
    ),
    # --- the partition's trust class, decided by comparison ---
    "update-partition-trust-granted": Seed(
        reason=(
            "The base as it stands: `PARTITION0` is the one partition, unrated and `non_trusted` by default, on the "
            "unrated `CORE0`. No partition declares a level, so neither trust rule can fire on either side of the "
            "grant, and the vector is about the act alone."
        ),
    ),
    "create-partition-trusted": Seed(
        reason=(
            "The base as it stands: the partition created is unrated beside the unrated `PARTITION0`, so no level "
            "stands for either trust rule to compare it against, and the outcome is clean."
        ),
    ),
    "update-partition-trust-protected": Seed(
        reason=(
            "A trusted partition with nothing rated beside it, so the baseline reports nothing and the vector is "
            "about the declaration that leaves `trusted`."
        ),
        edits=(
            SeedEdit(
                path="hardware/PARTITION0.yaml",
                document=PARTITION0_BASE | {"trust": "trusted"},
                reason=(
                    "`context.summary` states the partition `trusted` — the `before` of the expected delta. It is "
                    "unrated and alone, so `safety.trusted-partition-unrated` has no level above `QM` beside it."
                ),
            ),
        ),
    ),
    "update-partition-trust-confined": Seed(
        reason=(
            "The base as it stands: `PARTITION0` is `non_trusted` by default, and the change set moves it to the "
            "other confined class, which the guard does not ask about."
        ),
    ),
    "consistency-violation-memory-below-component": Seed(
        reason=(
            "A component rated D that declares a budget of `0` for a memory rated B — silent, because `0` declares "
            "no use — and the change set gives it a real budget. `ExampleSWC` declares its level itself and the "
            "requirement allocates nothing, so `ExampleConsumerSWC` derives `QM` and its own non-zero budget on "
            "`RAM0` is below the capability and silent too; the baseline is valid."
        ),
        edits=(
            SeedEdit(
                path="swc/example/ExampleSWC.yaml",
                document=example_swc(({"type": "timing", "period": 0.01},)) | {"asil": "D", "memory": {"RAM0": 0}},
                reason=(
                    "`context.summary` states `ExampleSWC` at D with a zero budget on `RAM0`. Declared rather than "
                    "derived, so the requirement stays unallocated and the consumer stays below the memory."
                ),
            ),
            SeedEdit(
                path="hardware/RAM0.yaml",
                document=RAM0_BASE | {"asil_capability": "B"},
                reason="`context.existing_elements` states hardware/RAM0 carrying a capability below the component.",
            ),
        ),
    ),
    "create-and-remove-duplicate-runnable-events": Seed(
        reason=(
            "The change set removes the 10 ms occurrence TWICE and adds a second 20 ms one, so the "
            "baseline has to hold two 10 ms events and one 20 ms event — the multiset case."
        ),
        edits=(
            SeedEdit(
                path="swc/example/ExampleSWC.yaml",
                document=example_swc(
                    [
                        {"type": "timing", "period": 0.01},
                        {"type": "timing", "period": 0.01},
                        {"type": "timing", "period": 0.02},
                    ]
                ),
                reason=(
                    "`context.existing_elements` states both a 0.01 and a 0.02 occurrence, and the two "
                    "removes take two 0.01 occurrences."
                ),
            ),
        ),
    ),
    "rename-swc-via-remove-create-and-reference-updates": Seed(
        reason="ExampleSWC, its connector and its requirement are all in the base.",
    ),
    "remove-memory-resource-with-referrers-cleared": Seed(
        reason="RAM0 and the two SWC memory entries are all in the base.",
    ),
    # --- negatives --------------------------------------------------------
    "envelope-change-set-without-baseline": Seed(
        reason="Refused by the envelope; the baseline model is irrelevant to the outcome.",
    ),
    "envelope-storage-path-as-address": Seed(
        reason="Refused by the envelope; the baseline model is irrelevant to the outcome.",
    ),
    "envelope-unknown-rename-operation": Seed(
        reason="ExampleSWC is in the base; the request is refused by the envelope regardless.",
    ),
    "traversal-identity-read-address": Seed(
        reason="`layers_present` lists all fifteen; the traversal is refused by the envelope regardless.",
    ),
    "traversal-identity-create-address": Seed(
        reason="float32_base is in the base; the traversal is refused by the envelope regardless.",
    ),
    "traversal-placement-value-create-payload": Seed(
        reason=(
            "`layers_present` lists all fifteen; ExampleSWC is in the base and SpeedSensorSWC is absent, "
            "so the only thing wrong with the change set is its placement value."
        ),
    ),
    "broken-reference-read-absent-element": Seed(
        reason=(
            "`layers_present` lists all fifteen; the base's swc layer holds ExampleSWC and "
            "ExampleConsumerSWC and no SpeedSensorSWC, which is the miss the read states."
        ),
    ),
    "unknown-field-swc-safety-level": Seed(
        reason="ExampleSWC is in the base.",
    ),
    "unknown-field-in-update-payload": Seed(
        reason="ExampleSWC and its pOut port are both in the base, so every address step resolves.",
    ),
    "immutable-field-runnable-renamed-by-collection-update": Seed(
        reason="ExampleSWC and its ExampleRun runnable are both in the base.",
    ),
    "immutable-field-memory-kind-discriminator": Seed(
        reason="RAM0 and the memory budget that names it are both in the base.",
    ),
    "identity-conflict-duplicate-data-type": Seed(
        reason="uint16_base is in the base — which is exactly the identity the create collides with.",
    ),
    "create-at-occupied-storage-target": Seed(
        reason=(
            "The vector needs a file whose basename is NOT the name it declares, which is the one form of "
            "identity/file-name divergence that is filesystem-independent: `data_types/implementation/Speed_kph.yaml` "
            "holds `VehicleSpeed_kph`, so the identity `Speed_kph` is free while its plain file name is held and the "
            "create takes the nearest free collision suffix. The other form — two identities differing only in case — "
            "reproduces the same condition only on a case-insensitive filesystem, and a seed that put two case-variant "
            "file names in one directory would be refused by `storage.filename-case-collision` on a case-sensitive "
            "one, so it cannot be an acceptance fixture."
        ),
        edits=(
            SeedEdit(
                path="data_types/implementation/Speed_kph.yaml",
                document=VEHICLE_SPEED_KPH,
                reason=(
                    "`context.occupied_targets` states implementation_types/Speed_kph, and `context.existing_elements` "
                    "states the element the file actually declares."
                ),
            ),
        ),
    ),
    "update-at-relocated-storage-target": Seed(
        reason=(
            "The same divergence the `create` vector needs, seen from the verb that finds a file rather than "
            "allocating one: `data_types/implementation/Speed_kph.yaml` declares `VehicleSpeed_kph`, so the element is "
            "addressable while its file is named otherwise, and the update is written into that file."
        ),
        edits=(
            SeedEdit(
                path="data_types/implementation/Speed_kph.yaml",
                document=VEHICLE_SPEED_KPH,
                reason=(
                    "`context.occupied_targets` states implementation_types/Speed_kph, and `context.existing_elements` "
                    "states the element the file actually declares."
                ),
            ),
        ),
    ),
    "identity-conflict-same-identity-group-move": Seed(
        reason="ExampleSWC, IExample and RAM0 are all in the base.",
    ),
    "schema-violation-collection-omitted-by-member-update": Seed(
        reason="ExampleSWC, its ExampleRun runnable and that runnable's timing event are all in the base.",
    ),
    "schema-violation-negative-wcet": Seed(
        reason="Task_10ms is in the base.",
    ),
    "additional-violations-unknown-field-and-immutable-field": Seed(
        reason="ExampleSWC, CORE0 and uint16_base are all in the base.",
    ),
    "partial-change-set-update-before-create": Seed(
        reason=(
            "SpeedSensorSWC must be ABSENT — the update names it before the create supplies it — while "
            "IVehicleSpeed and RAM must be present."
        ),
        edits=(
            SeedEdit(
                path="interfaces/IVehicleSpeed.yaml",
                document=IVEHICLE_SPEED_SEEDED,
                reason="`context.existing_elements` states interfaces/IVehicleSpeed.",
            ),
        ),
    ),
    "broken-reference-remove-referenced-interface": Seed(
        reason="IExample and the two ports that name it are all in the base.",
    ),
    "consistency-violation-connector-interface-mismatch": Seed(
        reason=(
            "The same bare base as the accepted half, `create-connector-between-compatible-interfaces`, and "
            "for the same reason: the two interfaces are the change set's own, so the fixture differs from "
            "that vector's in nothing at all and the ONE difference between the two exchanges is the data "
            "element the required interface asks for."
        ),
    ),
    "invalid-identifier-emitted-compu-method-overflow": Seed(
        reason="The enum it creates references nothing; `context` states no existing element at all.",
    ),
    "broken-reference-variable-access-unknown-variable": Seed(
        reason=(
            "The bare base: ExampleSWC and ExampleRun are in it and the component declares no variable, so the "
            "one defect is the access naming a variable nobody declares."
        ),
    ),
    "broken-reference-exclusive-area-unknown-area": Seed(
        reason=(
            "The bare base: ExampleSWC and ExampleRun are in it and the component declares no exclusive area, so "
            "the one defect is the entry naming an area nobody declares."
        ),
    ),
    "broken-reference-data-event-unknown-element": Seed(
        reason=(
            "The bare base: ExampleConsumerSWC's rIn requires IExample, which declares only value, so the one "
            "defect is the event naming an element its port's interface does not declare."
        ),
    ),
    "broken-reference-call-returned-event-unknown-call": Seed(
        reason=(
            "The bare base: no runnable of ExampleConsumerSWC calls anything, so the one defect is the "
            "call_returned event naming a pair no runnable of its component calls asynchronously."
        ),
    ),
    "consistency-violation-asynchronous-call-without-result": Seed(
        reason=(
            "The bare base, whose manifest states no arxml_version, so the project is judged at 4.2.2: "
            "IDiagnosticService declares ReadDtc, and the change set creates the port and the asynchronous call, "
            "so the one defect is the call no result point references (swc.call.async-without-result)."
        ),
    ),
    "invalid-identifier-operation-event-pair-overflow": Seed(
        reason=(
            "ExampleSWC and IDiagnosticService are in the base; the change set declares the operation, the port "
            "and the runnable the over-budget event names, so the one defect is the generated OIT_ name."
        ),
    ),
    "consistency-violation-second-root": Seed(
        reason=(
            "The bare base: `Root` is the one composition declaring `root: true`, and `Root2` is what the change "
            "set creates with the same flag. The exactly-one rule (`composition.multiple-roots`) is about the "
            "assembled result, so the baseline is valid and the outcome is not. An SWC no requirement links "
            "to is no refusal (pass D never sees it), so the tenth code's vector needs a rule that still "
            "refuses."
        ),
    ),
    "stale-baseline-change-set": Seed(
        reason="Task_10ms is in the base; the staleness is produced by `make_stale` after the token is read.",
    ),
    "plan-required-change-set-over-the-limit": Seed(
        reason="The base declares no unit, so only the number of the eleven units created stands against them.",
    ),
    "unauthorized-delta-empty-approved-scope": Seed(
        reason="ExampleConsumerSWC and its connector are in the base.",
    ),
    "broken-reference-task-on-undeclared-partition": Seed(
        reason=(
            "`PARTITION1` must be ABSENT — the task is repointed at a partition the model does not declare — while "
            "`Task_10ms` and `PARTITION0` are both in the base."
        ),
    ),
    "consistency-violation-second-processor": Seed(
        reason=(
            "`CPU` is the base's one processor and `CPU2` is what the change set creates; the exactly-one "
            "rule is about the assembled result, so the baseline is valid and the outcome is not."
        ),
    ),
    "consistency-violation-unreachable-memory": Seed(
        reason=(
            "`CORE1` and the partition on it must be PRESENT — that is the whole difference from "
            "`broken-reference-task-on-undeclared-partition`, whose fixture leaves the partition absent so the "
            "reference dangles one pass earlier. Everything else the vector needs is in the base: `Task_10ms` in "
            "`PARTITION0` on `CORE0`, `ExampleConsumerSWC` budgeting `RAM0`, and `RAM0.accessible` naming `CORE0` "
            "alone."
        ),
        edits=(
            SeedEdit(
                path="hardware/CORE1.yaml",
                document=CORE1_SEEDED,
                reason=(
                    "`context.existing_elements` states hardware/CORE1. Without it the partition on it is refused "
                    "by `hardware.partition-undeclared-core` as a `broken-reference` and "
                    "`hardware.unreachable-memory` — the rule this vector exists to pin — is never reached, because "
                    "its own guard skips a task whose core does not resolve."
                ),
            ),
            SeedEdit(
                path="hardware/PARTITION1.yaml",
                document=PARTITION1_SEEDED,
                reason=(
                    "`context.existing_elements` states hardware/PARTITION1, the partition the change set moves the "
                    "task into (contract `9.0.0`: a task reaches a core through a partition). Without it the change "
                    "set is refused by `hardware.undeclared-partition` one pass earlier."
                ),
            ),
        ),
    ),
    # --- the two codes the reference-role family divides between ---
    "reference-role-value-type-base-in-another-layer": Seed(
        reason=(
            "A reference type the change set's value type can name. The base declares twelve base types, the twelve "
            "value types over them and no reference type, so without one the only `base` on offer that resolves in "
            "`implementation_types` would be a value type. `Float32Ref` over `float32` is itself legal, so the "
            "baseline is valid and the change set creates the finding: since contract `8.0.0` a value type's `base` is "
            "looked up in `base_types` alone, where `Float32Ref` is not."
        ),
        edits=(
            SeedEdit(
                path="data_types/implementation/Float32Ref.yaml",
                document={"name": "Float32Ref", "kind": "reference_type", "base": "float32"},
                reason=(
                    "`context.existing_elements` states implementation_types/Float32Ref, the name the value "
                    "type's `base` names, declared in a layer other than the one that `base` is resolved in."
                ),
            ),
        ),
    ),
    "reference-role-value-type-undeclared-base": Seed(
        reason=(
            "None: the bare base IS the state. It declares `float32_base` and no `float16_base`, and the change set "
            "names the second — a name that resolves to nothing in any layer."
        ),
    ),
    # --- the mapping set layer, its three verbs and its pass-D refusal ---
    "create-application-type-and-mapping-set": Seed(
        reason=(
            "The bare base, and deliberately so. `float32` is the base's own and both elements the change set "
            "creates must be absent: `data_types/mapping_sets/` is present and empty in `examples/basic`, "
            "which is the state a project with no physical type is in and the one the vector's summary describes."
        ),
    ),
    "update-and-remove-mapping-sets": Seed(
        reason=(
            "Two application types and two mapping sets, none of which the base declares. `PhysicalMapping` holds "
            "the pair the change set re-points, `EngineSpeed_Rpm` is the type the added pair maps, and "
            "`LegacyMapping` is the element the change set removes -- an empty set, which is legal and is the "
            "cheapest element to remove without a referrer to clear."
        ),
        edits=(
            SeedEdit(
                path="data_types/application/VehicleSpeed_Kph.yaml",
                document=VEHICLE_SPEED_KPH_PHYSICAL,
                reason=(
                    "`context.existing_elements` states application_types/VehicleSpeed_Kph, the pair's application "
                    "side."
                ),
            ),
            SeedEdit(
                path="data_types/application/EngineSpeed_Rpm.yaml",
                document=ENGINE_SPEED_RPM,
                reason=(
                    "`context.existing_elements` states application_types/EngineSpeed_Rpm. Without it the created "
                    "pair's "
                    "`application` resolves to nothing and `mapping-set.unknown-application` refuses the change "
                    "set one pass earlier than the verbs this vector is about."
                ),
            ),
            SeedEdit(
                path="data_types/mapping_sets/PhysicalMapping.yaml",
                document=PHYSICAL_MAPPING,
                reason="`context.existing_elements` states the set and the pair inside it that the update re-points.",
            ),
            SeedEdit(
                path="data_types/mapping_sets/LegacyMapping.yaml",
                document=LEGACY_MAPPING,
                reason="`context.existing_elements` states mapping_sets/LegacyMapping, the element removed.",
            ),
        ),
    ),
    # The three implementation kinds and a composite map through the generic
    # engine, and `[constr_1066]`'s refusal of a map onto a pointer.
    "create-implementation-composites-and-composite-map": Seed(
        reason=(
            "The bare base, and deliberately so. `uint16` is the base's own and all six elements the change set "
            "creates must be absent; no port speaks the new application types, so nothing must be mapped and the "
            "record's pair is one a map may name."
        ),
    ),
    "consistency-violation-mapping-set-pointer-mapped": Seed(
        reason=(
            "The bare base: the change set creates the pointer, the application type and the pair, and `uint16`, "
            "the pointer's target, is the base's own — so the one defect is the map onto the pointer."
        ),
    ),
    "consistency-violation-application-type-unmapped": Seed(
        reason=(
            "The whole pairing has to stand in the baseline for the change set to break it: the application type, "
            "the set that pairs it, an interface typed by it, and a component with a port on that interface naming "
            "the set. The baseline is valid -- every port is covered -- and removing the one entry is what creates "
            "the finding."
        ),
        edits=(
            SeedEdit(
                path="data_types/application/VehicleSpeed_Kph.yaml",
                document=VEHICLE_SPEED_KPH_PHYSICAL,
                reason="`context.existing_elements` states application_types/VehicleSpeed_Kph, the unmapped type.",
            ),
            SeedEdit(
                path="data_types/mapping_sets/PhysicalMapping.yaml",
                document=PHYSICAL_MAPPING,
                reason=(
                    "`context.existing_elements` states mapping_sets/PhysicalMapping. It stays declared through the "
                    "change set: what is removed is the component's REFERENCE to it, so nothing dangles and the "
                    "refusal is the coverage rule rather than `swc.unknown-mapping-set`."
                ),
            ),
            SeedEdit(
                path="interfaces/IPhysicalSpeed.yaml",
                document=IPHYSICAL_SPEED,
                reason=(
                    "`context.existing_elements` states interfaces/IPhysicalSpeed. The rule reads the types a "
                    "port's interface puts on the bus, so a port alone would reach nothing."
                ),
            ),
            SeedEdit(
                path="swc/example/ExampleSWC.yaml",
                document=EXAMPLE_SWC_SPEAKING_A_PHYSICAL_TYPE,
                reason=(
                    "`context.existing_elements` states the component's `data_type_mappings` entry. The base's "
                    "`ExampleSWC` carries neither the port nor the entry."
                ),
            ),
        ),
    ),
    # The two external stub kinds, written through the generic engine, and their
    # three cross-element rules.
    "create-external-interface-and-type-stubs": Seed(
        reason=(
            "The bare base, and deliberately so. `ExampleConsumerSWC` and its port `rIn` are the base's own, and "
            "both stubs the change set creates must be absent — a project that has never met a reference into "
            "another file is the state the vector's summary describes."
        ),
    ),
    "consistency-violation-interface-external-incomplete-reference": Seed(
        reason=(
            "The bare base: the change set creates the one element the rule judges, and a stub nothing names is "
            "judged all the same, so no referrer has to be seeded."
        ),
    ),
    "consistency-violation-data-type-external-incomplete-reference": Seed(
        reason=(
            "The bare base, for the interface twin's reason: the stub the change set creates is the whole of what "
            "the rule reads."
        ),
    ),
    "consistency-violation-interface-init-on-external-type": Seed(
        reason=(
            "One implementation-type stub the base does not declare. The change set creates the interface whose "
            "data element is typed by it and carries an `init`, so the stub has to stand in the baseline for the "
            "type reference to resolve and for the refusal to be the `init` rule rather than an undeclared type."
        ),
        edits=(
            SeedEdit(
                path="data_types/implementation/ForeignSpeed_T.yaml",
                document=FOREIGN_SPEED_TYPE_STUB,
                reason=(
                    "`context.existing_elements` states implementation_types/ForeignSpeed_T, the stub the element "
                    "names."
                ),
            ),
        ),
    ),
    # The data description layers end to end: four reads of one model, one per
    # type layer and the mapping sets, so one name answered by two layers is
    # visible as two answers.
    **{
        f"read-{layer.replace('_', '-')}-layer": Seed(
            reason=(
                "The base plus one name declared in two layers: an application type and an implementation type "
                "both called `SyntheticTorque`, and the mapping set that pairs them. The four layer reads share this "
                "seed, so they are four answers about one model."
            ),
            edits=SAME_NAME_PAIR_EDITS,
        )
        for layer in ("application_types", "implementation_types", "base_types", "mapping_sets")
    },
    "create-same-name-application-and-implementation-types": Seed(
        reason=(
            "The bare base, and deliberately so: `float32_base` is the base's own, and every element the change set "
            "creates must be absent, the shared name in both layers included."
        ),
    ),
    "schema-violation-data-element-both-type-fields": Seed(
        reason=(
            "One application type the base does not declare, so that both type fields of the data element name a "
            "declared type and the refusal is the exactly-one rule rather than an undeclared type."
        ),
        edits=(SAME_NAME_PAIR_EDITS[0],),
    ),
    "schema-violation-data-element-no-type-field": Seed(
        reason="The bare base: the data element names no type at all, so nothing has to be declared for it.",
    ),
    "reference-role-data-element-type-in-another-layer": Seed(
        reason=(
            "One application type the base does not declare, and no implementation type of its name: the data "
            "element's `implementation_type` names it, so the name is declared, but in the other layer."
        ),
        edits=(SAME_NAME_PAIR_EDITS[0],),
    ),
    "consistency-violation-retired-data-types-directory": Seed(
        reason=(
            "The base plus one element file in each directory contract `8.0.0` retired: an implementation type "
            "directly in `data_types/` and a mapping set in a `mapping_sets/` directory at the model root — the "
            "layout every release before it wrote."
        ),
        edits=(
            SeedEdit(
                path="data_types/SyntheticTorque.yaml",
                document=SYNTHETIC_TORQUE_IMPLEMENTATION,
                reason="The retired `data_types` entry of the contract's `retiredStorage` table holds an element file.",
            ),
            SeedEdit(
                path="mapping_sets/SyntheticTorqueMapping.yaml",
                document={**SYNTHETIC_TORQUE_MAPPING, "maps": []},
                reason=(
                    "The retired `mapping_sets` entry holds an element file too, so the refusal names both retired "
                    "directories."
                ),
            ),
        ),
        baseline_valid=False,
        baseline_note=(
            "A model on a retired layout is not judged at all: every read of it is refused, the consistency check's "
            "included, because an element file the layers do not read would otherwise be silently left out. The "
            "refusal IS the state the exchange is written to describe."
        ),
        retired_layout=True,
    ),
    # The data description elements end to end: the three element layers read,
    # the elements created with the types naming them, the form rules, the
    # undeclared targets and a removal that leaves one.
    **{
        name: Seed(
            reason=(
                "The base plus the seven data description elements and types: a unit, a linear method naming it, a "
                "texttable, a data constraint, an application type naming the unit, the method and the constraint, "
                "and an enumeration and a value type sharing the table. The element reads and the removal share "
                "this seed, so they are answers about one model."
            ),
            edits=DATA_DESCRIPTION_ELEMENT_EDITS,
        )
        for name in (
            "read-units-layer",
            "read-compu-methods-layer",
            "read-data-constraints-layer",
            "read-compu-methods-texttable-element",
            "consistency-violation-remove-unit-elements-name",
        )
    },
    "create-unit-linear-and-application-type": Seed(
        reason=(
            "The bare base, and deliberately so: the base declares no element of the three element layers, and "
            "every element the change set creates must be absent."
        ),
    ),
    "create-texttable-enum-and-value-type": Seed(
        reason=(
            "The bare base: `uint8_base` is the base's own, and the table, the enumeration and the value type the "
            "change set creates must be absent."
        ),
    ),
    "schema-violation-application-type-unit-and-unit-ref": Seed(
        reason=(
            "One unit the base does not declare, so that the type's `unit_ref` names a declared unit and the "
            "refusal is the form rule rather than an undeclared target."
        ),
        edits=(DATA_DESCRIPTION_ELEMENT_EDITS[0],),
    ),
    "schema-violation-enum-literals-and-compu-method-ref": Seed(
        reason=(
            "One texttable the base does not declare, so that the enumeration's `compu_method_ref` names a "
            "declared table and the refusal is the form rule rather than an undeclared target."
        ),
        edits=(DATA_DESCRIPTION_ELEMENT_EDITS[2],),
    ),
    "consistency-violation-undeclared-data-description-elements": Seed(
        reason=(
            "The bare base: it declares no element of the three element layers, so every reference the change set "
            "states names nothing."
        ),
    ),
    # Stated names and stub members: a stated behaviour and event
    # name, a stub listing the operation a call names, and the two refusals the
    # names and the lists add.
    "update-swc-stated-behaviour-and-event-names": Seed(
        reason=(
            "The bare base: `ExampleSWC` and its runnable `ExampleRun` are the base's own, and neither states a "
            "name, so the change set states the first behaviour and event names."
        ),
    ),
    "create-interface-stub-listing-operations-with-a-call": Seed(
        reason=(
            "The bare base: `ExampleConsumerSWC` and its runnable `ExampleConsumerRun` are the base's own, and the "
            "stub, the port and the call the change set creates must be absent."
        ),
    ),
    "consistency-violation-duplicate-event-name": Seed(
        reason=(
            "The bare base: the name the writer derives for `ExampleRun`'s one timing event, `TMT_ExampleRun`, is "
            "what the created event states, so nothing has to be seeded."
        ),
    ),
    "schema-violation-external-interface-member-of-wrong-kind": Seed(
        reason="The bare base: the stub the change set creates is the whole of what the rule reads.",
    ),
    # An `init` under an implementation type that references a table is the name
    # of one of the table's entries, and a number there is refused. One baseline
    # for both exchanges, so they are two answers about one model.
    **{
        name: Seed(
            reason=(
                "The base plus the texttable and the implementation value type naming it: the change set creates "
                "an interface whose data element is typed by the value type and states an `init`, so the type and "
                "its table have to stand in the baseline for the value to be judged against the table's entries."
            ),
            edits=(DATA_DESCRIPTION_ELEMENT_EDITS[2], DATA_DESCRIPTION_ELEMENT_EDITS[6]),
        )
        for name in ("create-interface-init-by-table-entry", "consistency-violation-interface-init-number-under-table")
    },
    # --- the instance identity ---
    "update-sequence-step-note-at-instance-address": Seed(
        reason=(
            "The base's one sequence step written with the other selector: `instance: ExampleConsumerSWC`, the root "
            "member that places `ExampleConsumerSWC` once. `Task_10ms` keeps its `swc` entry, so the baseline is valid "
            "only because the two selectors resolve to one scheduling identity."
        ),
        edits=(
            SeedEdit(
                path="sequences/task10ms_consumer_cycle.yaml",
                document={
                    "name": "task10ms_consumer_cycle",
                    "task": "Task_10ms",
                    "title": "Consumer task execution cycle",
                    "steps": [{"instance": "ExampleConsumerSWC", "runnable": "ExampleConsumerRun"}],
                },
                reason=(
                    "`context.summary` states the step written `instance: ExampleConsumerSWC`; the base writes it "
                    "with `swc`."
                ),
            ),
        ),
    ),
    "create-task-runnable-at-two-key-address": Seed(
        reason="`Task_10ms`, `ExampleSWC.ExampleRun` and its 10 ms timing event are all in the base.",
    ),
    "schema-violation-task-runnable-both-selectors": Seed(
        reason="`Task_10ms`, `ExampleSWC.ExampleRun` and the root member `ExampleSWC` are all in the base.",
    ),
    "schema-violation-sequence-step-without-runnable": Seed(
        reason="`Task_10ms` is in the base, and no scenario of the name the change set creates.",
    ),
}
