"""Reserved names, identifiers, the init-constant and access-point budgets, stated names (``name_policies.py``)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml
from component_import_support import (
    CLOSURE_TYPE_NAMES,
    build_source_model,
    export_target,
    export_with_foreign_access,
    send_point_xml,
    type_layer_elements,
    write_source_yaml,
)
from fixed_uuids import without_uuids
from golden_models import ACCESS_POINTS_MODEL_ROOT
from model_files import model_element_path, write_model_element
from project_support import files_of, init_project
from swcraft_tools.arxml_import import ExportDecisions, MappedInterfaces, map_data_types, map_interfaces, map_swcs
from swcraft_tools.arxml_reader import read_arxml
from swcraft_tools.component_exchange import (
    ComponentImportConflictError,
    ReservedNameError,
    export_component,
    import_component,
)
from swcraft_tools.component_exchange.name_policies import (
    access_point_collisions,
    illegal_identifiers,
    reserved_name_violations,
)
from swcraft_tools.data_description import read_data_description
from swcraft_tools.identifier import MAX_IDENTIFIER_LENGTH, REASON_LENGTH, REASON_PATTERN
from swcraft_tools.reader import read_swc_model
from swcraft_tools.schema import (
    ApplicationDataType,
    BaseDataType,
    Conversion,
    CSArgument,
    CSInterface,
    CSOperation,
    DataElement,
    EnumDataType,
    EnumLiteral,
    Port,
    RecordDataType,
    RecordField,
    ReferenceDataType,
    Runnable,
    SRInterface,
    SWComponent,
    TimingEvent,
    ValueDataType,
    ValueRange,
)
from swcraft_tools.validator import (
    data_type_layer,
)
from swcraft_tools.writer import generate_arxml
from swcraft_tools.writer.arxml_generation import (
    CALL_POINT_PREFIX,
    IMPLEMENTATION_SUFFIX,
    INTERNAL_BEHAVIOR_SUFFIX,
    READ_ACCESS_PREFIX,
    TIMING_EVENT_PREFIX,
    WRITE_ACCESS_PREFIX,
    access_point_name,
    init_constant_name,
)


def _renamed_export(tmp_path: Path, old: str, new: str) -> Path:
    """The TargetSwc export with *old* replaced by *new* throughout, references included."""
    _, arxml = export_target(tmp_path)
    tampered = tmp_path / "tampered.arxml"
    tampered.write_text(arxml.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    return tampered


# Reserved names and identifier conformance


class TestReservedNames:
    """An import may not produce a model the writer refuses to emit.

    The import reaches the model through ``map_swcs()``/``map_data_types()``, never
    through ``write_element``'s guard; the component-side reserved set is
    ``{A}_Implementation`` beside a declared ``A``.
    """

    def test_an_implementation_suffixed_name_colliding_with_the_target_is_refused(self, tmp_path: Path) -> None:
        """Only visible on the **merged** model: legal in isolation, reserved beside ``Base``."""
        tampered = _renamed_export(tmp_path, "TargetSwc", f"Base{IMPLEMENTATION_SUFFIX}")
        project = init_project(tmp_path / "proj")
        write_source_yaml(
            project / "model" / "swc" / "existing" / "Base.yaml",
            {"name": "Base", "type": "application", "ports": [], "runnables": []},
        )
        before = files_of(project / "model")

        with pytest.raises(ReservedNameError, match="SWC-IMPLEMENTATION"):
            import_component(str(tampered), str(project / "model"))

        assert files_of(project / "model") == before

    def test_an_implementation_suffixed_name_alone_is_allowed(self, tmp_path: Path) -> None:
        """``_Implementation`` is not a reserved suffix on its own."""
        tampered = _renamed_export(tmp_path, "TargetSwc", f"Unrelated{IMPLEMENTATION_SUFFIX}")
        project = init_project(tmp_path / "proj")

        report = import_component(str(tampered), str(project / "model"))

        assert report.swc_action == "created"

    def test_the_former_fixed_name_is_no_longer_reserved(self, tmp_path: Path) -> None:
        """A declared type named ``DataTypeMappingSet`` imports: the writer owns no fixed data type name.

        A mapping set is a declared element of its own layer, so the name collides with nothing.
        """
        source_root = build_source_model(tmp_path)
        arxml = tmp_path / "OtherSwc.arxml"
        export_component(source_root, "OtherSwc", str(arxml))
        tampered = tmp_path / "tampered.arxml"
        tampered.write_text(
            arxml.read_text(encoding="utf-8").replace("Other_T", "DataTypeMappingSet"), encoding="utf-8"
        )
        project = init_project(tmp_path / "proj")

        report = import_component(str(tampered), str(project / "model"))

        assert "DataTypeMappingSet" in report.created_data_types

    def test_a_composition_of_the_incoming_components_name_is_refused(self, tmp_path: Path) -> None:
        """A composition named like the incoming component, in the package both are written in, is refused.

        The export names `/ComponentTypes` itself and the composition declares no `package`, so the one
        package is certain. The import reads `compositions/`; otherwise it writes a project `check-model` and
        `generate arxml` refuse. Two packages are `test_package_placement_import.py`'s.
        """
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        write_source_yaml(
            project / "model" / "compositions" / "TargetSwc.yaml",
            {"name": "TargetSwc", "title": "A composition claiming the component's name"},
        )
        before = files_of(project / "model")

        with pytest.raises(ReservedNameError, match="TargetSwc"):
            import_component(str(arxml), str(project / "model"))

        assert files_of(project / "model") == before

    def test_a_composition_named_after_the_incoming_components_implementation_is_refused(self, tmp_path: Path) -> None:
        """The other half of the same package: the generated name, not the declared one."""
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        colliding = f"TargetSwc{IMPLEMENTATION_SUFFIX}"
        write_source_yaml(
            project / "model" / "compositions" / f"{colliding}.yaml",
            {"name": colliding, "title": "A composition claiming the generated implementation name"},
        )
        before = files_of(project / "model")

        with pytest.raises(ReservedNameError, match="SWC-IMPLEMENTATION"):
            import_component(str(arxml), str(project / "model"))

        assert files_of(project / "model") == before

    def test_the_refused_composition_model_really_is_one_the_writer_rejects(self, tmp_path: Path) -> None:
        """The claim behind the two refusals above, on the writer itself."""
        source_root = build_source_model(tmp_path)
        write_source_yaml(
            Path(source_root) / "compositions" / "TargetSwc.yaml",
            {"name": "TargetSwc", "title": "A composition claiming the component's name"},
        )
        with pytest.raises(ValueError, match="Colliding /ComponentTypes"):
            generate_arxml(source_root, str(tmp_path / "never-written.arxml"))
        assert not (tmp_path / "never-written.arxml").exists()

    def test_an_external_stubs_implementation_name_is_free(self, tmp_path: Path) -> None:
        """A stub's `{name}_Implementation` is free: a stub emits no `SWC-IMPLEMENTATION`.

        Refusing it would make the guard stricter than the writer.
        """
        tampered = _renamed_export(tmp_path, "TargetSwc", f"Stub{IMPLEMENTATION_SUFFIX}")
        project = init_project(tmp_path / "proj")
        write_source_yaml(
            project / "model" / "swc" / "external" / "Stub.yaml",
            {
                "name": "Stub",
                "type": "application",
                "external": True,
                "external_ref": "/Other/Project/Rte/Stub",
                "external_dest": "APPLICATION-SW-COMPONENT-TYPE",
                "ports": [],
                "runnables": [],
            },
        )

        report = import_component(str(tampered), str(project / "model"))

        assert report.swc_action == "created"

    def test_the_refused_model_really_is_one_the_writer_rejects(self, tmp_path: Path) -> None:
        """The claim behind the refusal, on the writer itself.

        A component named ``{A}_Implementation`` beside ``A`` shares a ``SHORT-NAME``
        with the ``SWC-IMPLEMENTATION`` the writer generates for ``A``.
        """
        source_root = build_source_model(tmp_path)
        swc_file = next((Path(source_root) / "swc").rglob("TargetSwc.yaml"))
        collides = f"OtherSwc{IMPLEMENTATION_SUFFIX}"
        swc_file.write_text(swc_file.read_text(encoding="utf-8").replace("TargetSwc", collides), encoding="utf-8")
        with pytest.raises(ValueError, match=collides):
            generate_arxml(source_root, str(tmp_path / "never-written.arxml"))
        assert not (tmp_path / "never-written.arxml").exists()


class TestReservedDataTypeNamesInBothDirections:
    """Reserved data type names are checked in both directions over the merged model.

    Iterating the imported names only would miss a target holding the derived name while the import brings the base
    name.
    """

    @staticmethod
    def _target_with(tmp_path: Path, data_type: dict[str, Any]) -> Path:
        project = init_project(tmp_path / "proj")
        write_source_yaml(model_element_path(project / "model", data_type["name"], kind="application_type"), data_type)
        return project

    def test_the_target_holding_the_suffixed_name_is_refused(self, tmp_path: Path) -> None:
        """Reverse direction: the import brings the enum, the target holds ``{enum}_CompuMethod``.

        The form collides only with a type of the enum's own package, so the occupant is
        an application type.
        """
        _, arxml = export_target(tmp_path)
        project = self._target_with(tmp_path, {"name": "Gear_T_CompuMethod", "kind": "application_type"})
        before = files_of(project / "model")

        with pytest.raises(ReservedNameError, match="Gear_T_CompuMethod"):
            import_component(str(arxml), str(project / "model"))

        assert files_of(project / "model") == before

    def test_the_model_the_reverse_direction_refuses_really_is_ungenerable(self, tmp_path: Path) -> None:
        """The claim behind the refusal: what the import would have produced is ungenerable.

        The occupant is an application type; a base type would be refused only for its
        missing ``native_declaration``.
        """
        source_root = build_source_model(tmp_path)
        write_model_element(Path(source_root), {"name": "Gear_T_CompuMethod", "kind": "application_type"})

        with pytest.raises(ValueError, match=r"\['Gear_T_CompuMethod'\] collide with auto-generated"):
            generate_arxml(source_root, str(tmp_path / "never-written.arxml"))

    def test_a_suffixed_name_over_a_composite_base_is_allowed(self, tmp_path: Path) -> None:
        """Kind-scoped, like ``check_data_type_names``: ``Pose_T_CompuMethod`` beside a record is free.

        The writer emits a ``COMPU-METHOD`` only for an enum.
        """
        source_root = build_source_model(tmp_path)
        write_model_element(Path(source_root), {"name": "Pose_T_CompuMethod", "kind": "application_type"})
        # the writer's own verdict on the same merged model
        generate_arxml(source_root, str(tmp_path / "generated.arxml"))

        violations = reserved_name_violations(
            SWComponent(name="Unrelated", ports=[], runnables=[]),
            [ApplicationDataType(name="Pose_T_CompuMethod", kind="application_type")],
            {},
            set(),
            # Keyed `(layer, name)` over all three layers, as `import_component` reads its target.
            {(data_type_layer(d), d.name): d for d in read_data_description(source_root).data_types},
            [],
            {},
        )

        assert violations == []

    def test_a_pair_wholly_inside_the_target_is_not_blamed_on_the_import(self, tmp_path: Path) -> None:
        """An already-broken target must not make every component unimportable."""
        enum = EnumDataType(name="Mode_T", kind="enum", literals=[EnumLiteral(name="OFF", value=0)])
        derived = ApplicationDataType(name="Mode_T_CompuMethod", kind="application_type")

        violations = reserved_name_violations(
            SWComponent(name="Unrelated", ports=[], runnables=[]),
            [],
            {},
            set(),
            {("application_types", enum.name): enum, ("application_types", derived.name): derived},
            [],
            {},
        )

        assert violations == []


class TestIdentifierViolations:
    """``illegal_identifiers``: every declared or generated ``SHORT-NAME`` an import writes is legal.

    A legal AUTOSAR ``Identifier`` is ``[a-zA-Z][a-zA-Z0-9_]*``, at most 128 characters.
    Driven on the mapped objects so each nested offender (a CS argument, a record field)
    is reachable one at a time.
    """

    _LONG = "A" * 124  # 124 + '_impl' == 129: one over the limit

    @staticmethod
    def _swc(name: str = "TargetSwc", **overrides: Any) -> SWComponent:
        return SWComponent(name=name, **{"ports": [], "runnables": [], **overrides})

    def test_a_conforming_closure_reports_nothing(self, tmp_path: Path) -> None:
        """The exported closure, mapped exactly as the import maps it."""
        _, arxml = export_target(tmp_path)
        model = read_arxml(str(arxml))
        forms: list = []
        data_types, registry, _skips = map_data_types(model, elements=forms)
        interfaces, iface_skips = map_interfaces(ExportDecisions(model), registry, data_types, elements=forms)
        swcs, _ = map_swcs(
            ExportDecisions(model), MappedInterfaces(interfaces, iface_skips), port_inits={}, variable_types={}
        )

        assert illegal_identifiers(swcs[0].swc, interfaces, data_types) == []

    def test_every_nested_name_is_covered_and_all_are_reported_at_once(self) -> None:
        """One call, one full list — the sender fixes their export in one pass."""
        swc = self._swc(
            "My SWC",
            ports=[Port(name="p Speed", direction="provide", interface="ISpeed")],
            runnables=[Runnable(name="9Run", events=[])],
        )
        interfaces: list[Any] = [
            SRInterface(
                name="I Speed",
                kind="sender_receiver",
                data_elements=[DataElement(name="sp eed", implementation_type="uint8")],
            ),
            CSInterface(
                name="ICalib",
                kind="client_server",
                operations=[
                    CSOperation(
                        name="Set Offset",
                        arguments=[CSArgument(name="1raw", direction="in", implementation_type="uint8")],
                    )
                ],
            ),
        ]
        data_types: list[Any] = [
            BaseDataType(name="ui nt8", kind="base_type", size=8, encoding="NONE"),
            EnumDataType(name="Gear_T", kind="enum", literals=[EnumLiteral(name="PARK 1", value=0)]),
            RecordDataType(name="Pose_T", kind="record", fields=[RecordField(name="x-coord", type="uint8")]),
        ]

        violations = illegal_identifiers(swc, interfaces, data_types)

        offenders = [
            "My SWC",
            "p Speed",
            "9Run",
            "I Speed",
            "sp eed",
            "Set Offset",
            "1raw",
            "ui nt8",
            "PARK 1",
            "x-coord",
        ]
        assert len(violations) == len(offenders)
        for offender in offenders:
            assert any(f"'{offender}'" in line for line in violations), offender
        assert all(REASON_PATTERN in line for line in violations)

    def test_a_declared_offender_is_reported_once_not_once_per_generated_form(self) -> None:
        """A primitive reserves three generated forms; a bad name is still one root cause."""
        bad = BaseDataType(name="ui nt8", kind="base_type", size=8, encoding="NONE")

        violations = illegal_identifiers(self._swc(), [], [bad])

        assert len(violations) == 1

    def test_a_legal_swc_name_with_an_illegal_internal_behavior_form_is_reported(self) -> None:
        """``_Implementation`` fits at 112 characters and ``_InternalBehavior`` (17) does not.

        The declared name does not predict it.
        """
        name = "S" * 112
        assert len(f"{name}{IMPLEMENTATION_SUFFIX}") <= MAX_IDENTIFIER_LENGTH, "precondition"

        violations = illegal_identifiers(self._swc(name), [], [])

        assert len(violations) == 1
        assert f"{name}{INTERNAL_BEHAVIOR_SUFFIX}" in violations[0]
        assert REASON_LENGTH in violations[0]

    def test_event_names_are_checked_after_the_writers_retroactive_counter(self) -> None:
        """``TMT_{runnable}`` fits; ``TMT_{runnable}_0`` does not.

        Two timing events on one runnable make the writer rename the first one
        retroactively; checking ``TMT_{runnable}`` would report nothing.
        """
        name = "R" * 124  # TMT_ + 124 == 128 exactly
        runnable = Runnable(
            name=name, events=[TimingEvent(type="timing", period=0.01), TimingEvent(type="timing", period=0.02)]
        )
        assert len(f"{TIMING_EVENT_PREFIX}{name}") == MAX_IDENTIFIER_LENGTH, "precondition"

        violations = illegal_identifiers(self._swc(runnables=[runnable]), [], [])

        assert len(violations) == 2
        assert f"{TIMING_EVENT_PREFIX}{name}_0" in violations[0]
        assert f"{TIMING_EVENT_PREFIX}{name}_1" in violations[1]

    def test_the_generated_data_type_forms_are_kind_scoped(self) -> None:
        """The generated data type forms follow the writer's own scope.

        ``_CompuMethod`` is scoped to the enum kind, the three application forms to the
        fields an application type declares, so naming all three unconditionally would be
        stricter than the writer. A value or reference type mints nothing.
        """
        primitive = BaseDataType(name=self._LONG, kind="base_type", size=8, encoding="NONE")
        enum = EnumDataType(name=self._LONG, kind="enum", literals=[EnumLiteral(name="PARK", value=0)])
        alias = ValueDataType(name=self._LONG, kind="value_type", base="uint8")
        reference = ReferenceDataType(name=self._LONG, kind="reference_type", base="uint8")
        record = RecordDataType(name=self._LONG, kind="record", fields=[RecordField(name="x", type="uint8")])
        bare_application = ApplicationDataType(name=self._LONG, kind="application_type")
        full_application = ApplicationDataType(
            name=self._LONG,
            kind="application_type",
            unit="km/h",
            conversion=Conversion(factor=0.1, offset=0.0),
            range=ValueRange(min=0.0, max=400.0),
        )

        def _forms(dt: Any) -> list[str]:
            return [
                suffix
                for suffix in ("_impl", "_CompuMethod", "_AppView", "_Unit", "_Compu", "_Range")
                if _reported(dt, suffix)
            ]

        def _reported(dt: Any, suffix: str) -> bool:
            return any(f"{self._LONG}{suffix}'" in line for line in illegal_identifiers(self._swc(), [], [dt]))

        assert _forms(primitive) == []
        assert _forms(enum) == ["_CompuMethod"]
        assert _forms(alias) == []
        assert _forms(reference) == []
        assert _forms(record) == []
        assert _forms(bare_application) == []
        assert _forms(full_application) == ["_Unit", "_Compu", "_Range"]

    def test_a_registry_renamed_type_is_reported_under_the_name_the_export_declared(self) -> None:
        """A type ``map_data_types()`` renamed is reported under the name the export declared.

        Two same-named types in two packages leave the loser as ``{bare}_app``
        (``PathRegistry._reserve()``); this message precedes the rename's refusal, so
        ``PathRegistry.source_names`` maps it back and the emitted name is named as context.
        """
        renamed = BaseDataType(name="My Type_app", kind="base_type", size=8, encoding="NONE")

        violations = illegal_identifiers(self._swc(), [], [renamed], {("base_types", "My Type_app"): "My Type"})

        assert violations == [
            f"Data type name 'My Type' (mapped to 'My Type_app') is not a legal AUTOSAR Identifier: {REASON_PATTERN}"
        ]


# The init constant `{I}_{E}_Init` on the component-import path, which never
# renames: its length is `illegal_identifiers`' (a joint budget over two
# declared names), both collision halves are `reserved_name_violations`', over
# the merged model.


def _sr_iface(name: str, element_name: str = "value", type_name: str = "uint8") -> SRInterface:
    return SRInterface(
        name=name, kind="sender_receiver", data_elements=[DataElement(name=element_name, implementation_type=type_name)]
    )


class TestTheInitConstantCollisionsFailClosed:
    """Both collision halves, over the merged model, in both directions.

    A pair wholly inside the target is never blamed on the import.
    """

    @staticmethod
    def _violations(*, interfaces: list[Any] | None = None, target: list[Any] | None = None) -> list[str]:
        return reserved_name_violations(
            SWComponent(name="Unrelated", ports=[], runnables=[]),
            [],
            {},
            set(),
            {},
            list(interfaces or []),
            {iface.name: iface for iface in (target or [])},
        )

    def test_the_import_brings_the_interface_named_like_a_target_pairs_constant(self) -> None:
        colliding = init_constant_name("ISpeed", "speed")

        violations = self._violations(interfaces=[_sr_iface(colliding, "x")], target=[_sr_iface("ISpeed", "speed")])

        assert len(violations) == 1, violations
        assert colliding in violations[0] and "CONSTANT-SPECIFICATION" in violations[0]

    def test_the_import_brings_the_pair_whose_constant_the_target_declares(self) -> None:
        colliding = init_constant_name("ISpeed", "speed")

        violations = self._violations(interfaces=[_sr_iface("ISpeed", "speed")], target=[_sr_iface(colliding, "x")])

        assert len(violations) == 1, violations
        assert colliding in violations[0]

    def test_a_client_server_interface_named_like_a_constant_is_refused_too(self) -> None:
        """A CS interface derives no constant and is still a sibling of one."""
        colliding = init_constant_name("ISpeed", "speed")
        cs = CSInterface(
            name=colliding,
            kind="client_server",
            operations=[
                CSOperation(name="Op", arguments=[CSArgument(name="a", direction="in", implementation_type="uint8")])
            ],
        )

        violations = self._violations(interfaces=[cs], target=[_sr_iface("ISpeed", "speed")])

        assert len(violations) == 1, violations

    def test_the_underscore_ambiguity_across_the_merge_is_refused(self) -> None:
        """The underscore ambiguity across the merge is refused.

        Interface ``A_B`` element ``C`` and interface ``A`` element ``B_C``
        derive one ``SHORT-NAME``; the merge is what makes them meet."""
        assert init_constant_name("A_B", "C") == init_constant_name("A", "B_C")

        violations = self._violations(interfaces=[_sr_iface("A_B", "C")], target=[_sr_iface("A", "B_C")])

        assert len(violations) == 1, violations
        assert init_constant_name("A_B", "C") in violations[0]
        assert "'A_B'" in violations[0] and "'B_C'" in violations[0]

    def test_a_pair_wholly_inside_the_target_is_not_blamed_on_the_import(self) -> None:
        colliding = init_constant_name("ISpeed", "speed")

        assert self._violations(target=[_sr_iface("ISpeed", "speed"), _sr_iface(colliding, "x")]) == []
        assert self._violations(target=[_sr_iface("A_B", "C"), _sr_iface("A", "B_C")]) == []

    def test_a_conforming_merge_reports_nothing(self) -> None:
        assert self._violations(interfaces=[_sr_iface("ISpeed", "speed")], target=[_sr_iface("IOther", "v")]) == []


class TestTheInitConstantJointBudgetOnTheImportPath:
    """The length half: ``{I}_{E}_Init`` spends six characters, leaving the two declared names 122."""

    @staticmethod
    def _swc() -> SWComponent:
        return SWComponent(name="TargetSwc", ports=[], runnables=[])

    def test_an_over_long_pair_is_reported(self) -> None:
        interface_name, element_name = "I" * 62, "E" * 61
        emitted = init_constant_name(interface_name, element_name)
        assert len(emitted) == MAX_IDENTIFIER_LENGTH + 1, "precondition"

        violations = illegal_identifiers(self._swc(), [_sr_iface(interface_name, element_name)], [])

        assert len(violations) == 1, violations
        assert emitted in violations[0]
        assert REASON_LENGTH in violations[0]

    def test_a_pair_on_the_joint_budget_is_accepted(self) -> None:
        interface_name, element_name = "I" * 61, "E" * 61
        assert len(init_constant_name(interface_name, element_name)) == MAX_IDENTIFIER_LENGTH, "precondition"

        assert illegal_identifiers(self._swc(), [_sr_iface(interface_name, element_name)], []) == []

    def test_the_pair_form_is_checked_only_when_both_declared_names_conform(self) -> None:
        """One bad declared name is one root cause, not two findings."""
        violations = illegal_identifiers(self._swc(), [_sr_iface("I" * 62, "E E")], [])

        assert len(violations) == 1, violations
        assert REASON_PATTERN in violations[0]

    def test_a_client_server_interface_derives_no_constant(self) -> None:
        cs = CSInterface(
            name="I" * 128,
            kind="client_server",
            operations=[
                CSOperation(name="Op", arguments=[CSArgument(name="a", direction="in", implementation_type="uint8")])
            ],
        )

        assert illegal_identifiers(self._swc(), [cs], []) == []


class TestTheInitConstantAbortsAComponentImportAtomically:
    """End to end through ``import_component``: refused, nothing written."""

    def test_a_declared_interface_named_like_a_constant_aborts(self, tmp_path: Path) -> None:
        tampered = _renamed_export(tmp_path, "ICalib", init_constant_name("ISpeed", "speed"))
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")

        with pytest.raises(ReservedNameError, match="CONSTANT-SPECIFICATION"):
            import_component(str(tampered), str(project / "model"))

        assert files_of(project / "model") == before

    def test_the_underscore_ambiguity_against_the_target_aborts(self, tmp_path: Path) -> None:
        """The underscore ambiguity against the target fails closed: this path never renames.

        ``import model`` writes such a project and leaves the refusal to ``check-model``;
        the two paths differ on the repair, never on the verdict.
        """
        _source_root, arxml = export_target(tmp_path)
        tampered = tmp_path / "tampered.arxml"
        tampered.write_text(arxml.read_text(encoding="utf-8").replace("pose", "speed_x"), encoding="utf-8")
        project = init_project(tmp_path / "proj")
        write_model_element(project / "model", {"name": "uint8", "kind": "base_type", "size": 8, "encoding": "NONE"})
        # A data element names an implementation type, so a value type over the base type.
        write_model_element(project / "model", {"name": "uint8_v", "kind": "value_type", "base": "uint8"})
        write_source_yaml(
            project / "model" / "interfaces" / "ISpeed_speed.yaml",
            {
                "name": "ISpeed_speed",
                "kind": "sender_receiver",
                "data_elements": [{"name": "x", "implementation_type": "uint8_v"}],
            },
        )
        before = files_of(project / "model")

        with pytest.raises(ReservedNameError, match="CONSTANT-SPECIFICATION") as raised:
            import_component(str(tampered), str(project / "model"))

        assert init_constant_name("ISpeed", "speed_x") in str(raised.value)
        assert files_of(project / "model") == before


# The three access-point forms on the component-import path: the length of
# `R_{port}_{element}`, `W_{port}_{element}` and `Call_{port}_{operation}` is
# `illegal_identifiers`' (joint budgets over two declared names), the collision
# `access_point_collisions`' -- a guard of its own, because an access point is no
# package-level name and the clash needs no target state.


def _access_swc(
    port_name: str,
    member_name: str,
    *,
    list_name: str = "reads",
    runnable_names: tuple[str, ...] = ("Run",),
    swc_name: str = "TargetSwc",
) -> SWComponent:
    """One component whose runnables each declare the same single access entry."""
    member_field = "operation" if list_name == "calls" else "element"
    return SWComponent(
        name=swc_name,
        ports=[
            Port(
                name=port_name,
                direction="provide" if list_name == "writes" else "require",
                interface="IAccess",
            )
        ],
        runnables=[
            Runnable(name=name, **{list_name: [{"port": port_name, member_field: member_name}]})
            for name in runnable_names
        ],
    )


def _access_pair(prefix: str, *, over: int = 0) -> tuple[str, str]:
    """A port name and a member name summing to *prefix*' joint budget plus *over*."""
    budget = MAX_IDENTIFIER_LENGTH - len(prefix) - 1 + over
    port_length = budget // 2
    return "P" * port_length, "M" * (budget - port_length)


#: Each access-point form with the list it derives from and its entry's member field.
_ACCESS_FORMS = [
    (READ_ACCESS_PREFIX, "reads", "element"),
    (WRITE_ACCESS_PREFIX, "writes", "element"),
    (CALL_POINT_PREFIX, "calls", "operation"),
]


class TestTheAccessPointJointBudgetsOnTheImportPath:
    """The length half: ``R_``/``W_`` leave a port and its member 125 characters, ``Call_`` 122.

    The two names live in different files (the port on the component, the member on
    the interface), so the message carries both.
    """

    @staticmethod
    def _violations(swc: SWComponent) -> list[str]:
        return illegal_identifiers(swc, [], [])

    @pytest.mark.parametrize("prefix, list_name, member_field", _ACCESS_FORMS, ids=lambda value: str(value))
    def test_an_over_budget_pair_is_reported(self, prefix: str, list_name: str, member_field: str) -> None:
        port_name, member_name = _access_pair(prefix, over=1)
        emitted = access_point_name(prefix, port_name, member_name)
        assert len(emitted) == MAX_IDENTIFIER_LENGTH + 1, "precondition"

        violations = self._violations(_access_swc(port_name, member_name, list_name=list_name))

        assert len(violations) == 1, violations
        assert emitted in violations[0]
        assert f"'{port_name}'" in violations[0] and f"'{member_name}'" in violations[0]
        assert member_field in violations[0]
        assert REASON_LENGTH in violations[0]

    @pytest.mark.parametrize("prefix, list_name, member_field", _ACCESS_FORMS, ids=lambda value: str(value))
    def test_a_pair_on_the_joint_budget_is_accepted(self, prefix: str, list_name: str, member_field: str) -> None:
        port_name, member_name = _access_pair(prefix)
        assert len(access_point_name(prefix, port_name, member_name)) == MAX_IDENTIFIER_LENGTH, "precondition"

        assert self._violations(_access_swc(port_name, member_name, list_name=list_name)) == []

    def test_the_pair_form_is_checked_only_when_both_declared_names_conform(self) -> None:
        """One bad declared name is one root cause; the port name is reported once, by the port walk."""
        port_name = "p Speed"
        violations = self._violations(_access_swc(port_name, "M" * 124))

        assert len(violations) == 1, violations
        assert REASON_PATTERN in violations[0]
        assert "generates the SHORT-NAME" not in violations[0]

    def test_a_runnable_declaring_no_access_derives_nothing(self) -> None:
        swc = SWComponent(name="TargetSwc", ports=[], runnables=[Runnable(name="R" * 128, events=[])])

        assert self._violations(swc) == []


class TestTheAccessPointCollisionFailsClosed:
    """The collision half: two different entries of one runnable deriving one ``SHORT-NAME``.

    ``access_point_name`` is not injective (port ``a_b`` element ``c`` and port ``a``
    element ``b_c`` both derive ``W_a_b_c``) and neither legal pair can be renamed, so
    the import fails closed. The scope is one runnable; no target state takes part.
    """

    #: Two entries of one runnable deriving one name.
    PAIRS = (("a_b", "c"), ("a", "b_c"))

    @classmethod
    def _colliding(cls, *, runnable_names: tuple[str, ...] = ("Run",)) -> SWComponent:
        return SWComponent(
            name="TargetSwc",
            ports=[Port(name=port, direction="provide", interface="IAccess") for port, _member in cls.PAIRS],
            runnables=[
                Runnable(name=name, writes=[{"port": port, "element": member} for port, member in cls.PAIRS])
                for name in runnable_names
            ],
        )

    def test_the_two_entries_really_derive_one_name(self) -> None:
        assert access_point_name(WRITE_ACCESS_PREFIX, "a_b", "c") == access_point_name(WRITE_ACCESS_PREFIX, "a", "b_c")

    def test_the_collision_is_reported_naming_both_entries_and_the_name(self) -> None:
        violations = access_point_collisions(self._colliding())

        assert len(violations) == 1, violations
        assert access_point_name(WRITE_ACCESS_PREFIX, "a_b", "c") in violations[0]
        for port, member in self.PAIRS:
            assert f"'{port}'" in violations[0] and f"'{member}'" in violations[0], violations[0]

    def test_the_same_pair_in_two_runnables_is_not_a_collision(self) -> None:
        one_entry = _access_swc("a_b", "c", list_name="writes", runnable_names=("One", "Two"))

        assert access_point_collisions(one_entry) == []

    def test_two_runnables_each_colliding_are_two_findings(self) -> None:
        assert len(access_point_collisions(self._colliding(runnable_names=("One", "Two")))) == 2

    def test_a_conforming_component_reports_nothing(self) -> None:
        assert access_point_collisions(_access_swc("pSpeed", "speed", list_name="writes")) == []

    def test_the_identifier_guard_is_not_the_one_that_finds_it(self) -> None:
        """The two guards divide: a collision is not an illegal ``Identifier``.

        The message a sender reads has to say which of the two it is."""
        assert illegal_identifiers(self._colliding(), [], []) == []


class TestAnAccessPointRefusalAbortsAComponentImportAtomically:
    """End to end through ``import_component``: refused, nothing written.

    Both shapes come only from a foreign export and would otherwise leave a project
    ``check-model`` refuses. A stated access-point name replaces the derived form both
    refusals judge, so each point is named as the writer derives it (or, for the second
    of the colliding pair, alike ignoring case, a name the settling pass declines).
    """

    def test_an_over_budget_pair_aborts_with_nothing_written(self, tmp_path: Path) -> None:
        port_name, member_name = _access_pair(WRITE_ACCESS_PREFIX, over=1)
        derived = access_point_name(WRITE_ACCESS_PREFIX, port_name, member_name)
        source = export_with_foreign_access(
            tmp_path, [port_name], [member_name], send_point_xml(derived, port_name, member_name)
        )
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")

        with pytest.raises(ReservedNameError) as raised:
            import_component(str(source), str(project / "model"))

        assert access_point_name(WRITE_ACCESS_PREFIX, port_name, member_name) in str(raised.value)
        assert f"'{port_name}'" in str(raised.value) and f"'{member_name}'" in str(raised.value)
        assert files_of(project / "model") == before

    def test_the_underscore_ambiguity_aborts_with_nothing_written(self, tmp_path: Path) -> None:
        source = export_with_foreign_access(
            tmp_path,
            ["pA_B", "pA"],
            ["C", "B_C"],
            send_point_xml("W_pA_B_C", "pA_B", "C"),
            send_point_xml("w_pa_b_c", "pA", "B_C"),
        )
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")

        with pytest.raises(ReservedNameError, match="access point SHORT-NAME") as raised:
            import_component(str(source), str(project / "model"))

        assert access_point_name(WRITE_ACCESS_PREFIX, "pA_B", "C") in str(raised.value)
        # One header for the three guards: the entries are *written* with one name.
        assert "two access entries of one runnable are written with one access point SHORT-NAME" in str(raised.value)
        assert files_of(project / "model") == before

    def test_the_same_export_without_the_second_point_imports(self, tmp_path: Path) -> None:
        """The control: one of the two entries alone is an ordinary import.

        So the refusals above are about the pair and not about the splice."""
        source = export_with_foreign_access(
            tmp_path, ["pA_B", "pA"], ["C", "B_C"], send_point_xml("Foreign_1", "pA_B", "C")
        )
        project = init_project(tmp_path / "proj")

        report = import_component(str(source), str(project / "model"))

        assert report.swc_action == "created"
        assert [(w.port, w.element) for w in read_swc_model(str(project / "model"))[0].runnables[0].writes] == [
            ("pA_B", "C")
        ]


class TestIdentifierConformanceFailsClosed:
    """Component import refuses a non-conforming name; it never renames.

    Unlike ``import model``, which renames and reports it: silently renaming an element
    inside a populated project would be worse than refusing the file.
    """

    def test_a_non_conforming_swc_name_aborts_atomically(self, tmp_path: Path) -> None:
        tampered = _renamed_export(tmp_path, "TargetSwc", "My SWC")
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")

        with pytest.raises(ReservedNameError, match="My SWC") as raised:
            import_component(str(tampered), str(project / "model"))

        assert raised.value.violations
        assert files_of(project / "model") == before
        assert not list((project / "model").rglob("*.tmp")), "a staged sibling survived the abort"

    def test_an_over_long_name_is_refused_under_the_name_the_export_declared(self, tmp_path: Path) -> None:
        """A 200-character record name is refused by name, never truncated.

        A record has no generated form, so only the length check refuses it; the shared ``PathRegistry`` does not cap
        the name at 128 characters before the check.
        """
        long_name = "P" * 200
        tampered = _renamed_export(tmp_path, "Pose_T", long_name)
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")

        with pytest.raises(ReservedNameError, match="not a legal AUTOSAR Identifier") as raised:
            import_component(str(tampered), str(project / "model"))

        assert any(long_name in violation and REASON_LENGTH in violation for violation in raised.value.violations), (
            raised.value.violations
        )
        assert files_of(project / "model") == before
        assert not list((project / "model").glob("data_types/**/P*.yaml")), "no truncated name may reach the target"

    def test_a_non_conforming_nested_name_aborts_the_whole_import(self, tmp_path: Path) -> None:
        """Not only the SWC name: one illegal nested name aborts the whole import.

        A legal component with one illegal CS operation argument is refused just the same."""
        tampered = _renamed_export(tmp_path, "<SHORT-NAME>samples<", "<SHORT-NAME>1samples<")
        project = init_project(tmp_path / "proj")
        before = files_of(project / "model")

        with pytest.raises(ReservedNameError, match="1samples"):
            import_component(str(tampered), str(project / "model"))

        assert files_of(project / "model") == before

    def test_the_message_names_the_element_the_name_and_the_reason(self, tmp_path: Path) -> None:
        """The sender has to be able to fix their export from the message alone."""
        tampered = _renamed_export(tmp_path, "TargetSwc", "My SWC")
        project = init_project(tmp_path / "proj")

        with pytest.raises(ReservedNameError) as raised:
            import_component(str(tampered), str(project / "model"))

        message = str(raised.value)
        assert "SWC name 'My SWC'" in message
        assert REASON_PATTERN in message
        assert "nothing written" in message

    def test_the_refused_export_really_is_one_the_writer_rejects(self, tmp_path: Path) -> None:
        """The claim behind the refusal, not just the refusal."""
        source_root = build_source_model(tmp_path)
        swc_file = next((Path(source_root) / "swc").rglob("TargetSwc.yaml"))
        swc_file.write_text(swc_file.read_text(encoding="utf-8").replace("TargetSwc", "My SWC"), encoding="utf-8")

        with pytest.raises(ValueError, match="My SWC"):
            generate_arxml(source_root, str(tmp_path / "never-written.arxml"))

        assert not (tmp_path / "never-written.arxml").exists()

    def test_a_non_conforming_name_the_target_already_had_is_not_blamed_on_the_import(self, tmp_path: Path) -> None:
        """An already-broken target does not make every component unimportable.

        The target's own names are ``check-model``'s to report.
        """
        _, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")
        write_model_element(project / "model", {"name": "bad name", "kind": "base_type", "size": 8, "encoding": "NONE"})

        report = import_component(str(arxml), str(project / "model"))

        assert report.swc_action == "created"

    def test_a_conforming_component_still_imports_pydantic_equal(self, tmp_path: Path) -> None:
        """The negative half: the new check must not touch the working case."""
        source_root, arxml = export_target(tmp_path)
        project = init_project(tmp_path / "proj")

        report = import_component(str(arxml), str(project / "model"))

        target_root = str(project / "model")
        source_swcs = {s.name: s for s in read_swc_model(source_root)}
        assert without_uuids(read_swc_model(target_root)[0]) == source_swcs["TargetSwc"]
        source_types = {d.name: d for d in type_layer_elements(source_root)}
        target_types = {d.name: without_uuids(d) for d in type_layer_elements(target_root)}
        assert sorted(target_types) == CLOSURE_TYPE_NAMES
        for name in CLOSURE_TYPE_NAMES:
            assert target_types[name] == source_types[name], name
        assert report.swc_action == "created"


# The stated names are compared as they stand


def _access_model_stating(tmp_path: Path, **names: str) -> Path:
    """``access_points`` with ``AccessSwc`` stating *names*: ``behavior_name``, ``event``, ``read``, ``call``.

    ``event`` names ``AccessMain``'s timing event, ``read`` its first read and
    ``call`` its call; every name is invented.
    """
    root = tmp_path / "source_model"
    shutil.copytree(ACCESS_POINTS_MODEL_ROOT, root)
    path = root / "swc" / "access" / "AccessSwc.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    main = document["runnables"][0]
    for key, name in names.items():
        if key == "behavior_name":
            document["behavior_name"] = name
        else:
            {"event": main["events"], "read": main["reads"], "call": main["calls"]}[key][0]["name"] = name
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")
    return root


def _access_swc_names(model_root: Path) -> tuple[str | None, str | None, str | None, str | None]:
    """``AccessSwc``'s stated behaviour name and ``AccessMain``'s stated event, first read and call names."""
    (swc,) = [swc for swc in read_swc_model(str(model_root)) if swc.name == "AccessSwc"]
    main = swc.runnables[0]
    return swc.behavior_name, main.events[0].name, main.reads[0].name, main.calls[0].name


class TestTheStatedNamesAreComparedAsTheyStand:
    """The stated names cross the exchange and the comparison takes them as they stand.

    The export writes a stated name as the element's ``SHORT-NAME``; the import states it
    again where it differs from the derived name (``settle_stated_names``), so equal names
    are no difference, a target stating none against a file stating one is a divergence,
    and ``--update`` carries the file's names. Limit: a stated name equal to the derived
    one writes the same bytes but reads back as none, so importing the target's own
    unchanged export is a conflict.
    """

    NAMES = {
        "behavior_name": "AccessBehaviour",
        "event": "Tick10ms",
        "read": "ReadSpeed",
        "call": "CallApply",
    }

    def test_equal_names_are_no_difference_and_a_target_stating_none_is_a_conflict(self, tmp_path: Path) -> None:
        project = init_project(tmp_path / "proj")
        plain = tmp_path / "plain.arxml"
        export_component(str(_access_model_stating(tmp_path / "a")), "AccessSwc", str(plain))
        stated = tmp_path / "stated.arxml"
        export_component(str(_access_model_stating(tmp_path / "b", **self.NAMES)), "AccessSwc", str(stated))
        import_component(str(plain), str(project / "model"))

        assert import_component(str(plain), str(project / "model")).swc_action == "unchanged"
        with pytest.raises(ComponentImportConflictError):
            import_component(str(stated), str(project / "model"))
        assert _access_swc_names(project / "model") == (None, None, None, None)

        assert import_component(str(stated), str(project / "model"), update=True).swc_action == "updated"
        assert _access_swc_names(project / "model") == tuple(self.NAMES.values())
        assert import_component(str(stated), str(project / "model")).swc_action == "unchanged"

    def test_a_target_name_equal_to_the_derived_one_differs_from_its_own_export(self, tmp_path: Path) -> None:
        target = _access_model_stating(tmp_path, behavior_name="AccessSwc_InternalBehavior", event="TMT_AccessMain")
        arxml = tmp_path / "AccessSwc.arxml"
        export_component(str(target), "AccessSwc", str(arxml))
        plain = tmp_path / "plain.arxml"
        export_component(str(_access_model_stating(tmp_path / "plain")), "AccessSwc", str(plain))
        assert arxml.read_bytes() == plain.read_bytes(), "a stated name equal to the derived one writes the same bytes"

        with pytest.raises(ComponentImportConflictError):
            import_component(str(arxml), str(target))

        assert _access_swc_names(target)[:2] == ("AccessSwc_InternalBehavior", "TMT_AccessMain")
