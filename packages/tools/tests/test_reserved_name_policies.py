"""The two first-party name policies must not mint what the other refuses.

SWCraft has two places that invent a data-type ``SHORT-NAME``:

* ``arxml_import/registry.py``'s ``_reserve()``, which resolves a bare-name collision
  by renaming the loser to ``{bare}_app`` (then ``{bare}_app_{lower_snake_package}``,
  then the unbounded counter form ``{bare}_{k}_app``). AUTOSAR scopes a short name to
  its package, so a bare-name collision is an ordinary import shape.
* the ``writer/arxml_generation`` package, which generates ``{x}_CompuMethod`` for an enum,
  ``{swc}_Implementation`` for a component and ``{x}_Unit`` / ``{x}_Compu`` /
  ``{x}_Range`` for an application type declaring the matching field, and *reserves*
  each: a model declaring one is refused by ``check-model`` and by the writer. The
  writer owns no fixed name. A form the writer stops generating is dropped by every
  policy below: a guard refusing a name generation accepts is stricter than the writer.

The disjointness is asserted over the whole reserved set rather than one name,
because the same collision is one lowercase suffix away for every generated name.
The end-to-end cases feed a real import back to ``check-model`` and the writer; the
other import tests stop at the mapped objects.

The writer's identifier refusals belong here too (their reporting twin is ``test_validator_identifier.py``): four
guards carry them, ``check_connector_names`` among them.

The write path, the eighth form, the access-point forms and the case fold are
``test_reserved_name_policies_forms.py``'s.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from itertools import islice
from pathlib import Path

import pytest
import yaml
from engine_model import commit, commit_on_scaffold, create
from engine_refusal import refused as engine_refused
from fixed_uuids import without_uuids
from golden_models import GOLDEN_MODEL_ROOTS, read_golden
from model_builders import write_processor, write_root_composition
from model_files import make_empty_model_root, model_element_path, write_project_manifest
from reserved_name_support import (
    APP_VIEW_SUFFIX,
    BAD_NAME,
    FLOAT32,
    IMPL_SUFFIX,
    WRITER_RESERVED_SUFFIXES,
    application_data_type,
    enum_data_type,
    import_into_fresh_project,
    layered_model_root,
    reconcile_elements,
    refused,
    seed_float32,
    seed_swc,
    swc_document,
    write_yaml,
)
from swcraft_tools.arxml_import import (
    ImportedSwc,
    NameCollisionError,
    PathRegistry,
    free_name,
    identifier_violations,
    map_data_types,
    reconcile,
    reserved_data_type_names,
    reserved_swc_names,
    run_import,
)
from swcraft_tools.arxml_import.registry import RENAME_SUFFIX, snake_case, stub_name
from swcraft_tools.arxml_reader import read_arxml
from swcraft_tools.identifier import MAX_IDENTIFIER_LENGTH, REASON_LENGTH, REASON_PATTERN, check_identifier
from swcraft_tools.reader import read_data_types, read_layer, read_swc_model
from swcraft_tools.schema import (
    ArrayDataType,
    BaseDataType,
    Composition,
    CompositionMember,
    Connector,
    ConnectorEndpoint,
    CSArgument,
    CSInterface,
    CSOperation,
    DataElement,
    EnumDataType,
    RecordDataType,
    RecordField,
    ReferenceDataType,
    SRInterface,
    SWComponent,
    ValueDataType,
)
from swcraft_tools.validator import (
    check_cross_layer_consistency,
    check_identifier_conformance,
)
from swcraft_tools.writer import (
    generate_arxml,
)
from swcraft_tools.writer.arxml_generation import (
    COMPOSITION_SWC_TAG,
    COMPU_METHOD_SUFFIX,
    COMPU_SUFFIX,
    IMPLEMENTATION_SUFFIX,
    INIT_CONSTANT_SUFFIX,
    INIT_EVENT_PREFIX,
    INTERNAL_BEHAVIOR_SUFFIX,
    RANGE_SUFFIX,
    RESERVED_DATA_TYPE_RULES,
    TIMING_EVENT_PREFIX,
    UNIT_SUFFIX,
)
from swcraft_tools.writer.arxml_generation.model_checks import check_connector_names

MAPPING_SET_NAME = "DataTypeMappingSet"


DATA_TYPES_FIXTURE = Path(__file__).parent / "fixtures" / "arxml" / "data_types.arxml"


#: **Empty**: the writer owns no fixed ``SHORT-NAME``. Kept, and quantified over
#: below, so it re-arms the day the writer mints a fixed name again; until then the
#: property's non-vacuous half is the suffix one.
_WRITER_RESERVED_NAMES: tuple[str, ...] = ()


class TestTheImporterCannotMintAReservedName:
    """The property, not the coincidence: no ``_reserve()`` output is reserved."""

    @pytest.mark.parametrize(
        "bare_name",
        [
            "Level",
            "DoorStateEnum",
            # names that already look like one of the writer's generated forms:
            # the kind-scoped one and one of the field-scoped three
            f"Speed{COMPU_METHOD_SUFFIX}",
            f"Speed{UNIT_SUFFIX}",
            # and one that looks like a form the writer has RETIRED, which the
            # registry may mint onto freely -- the disjointness must not depend
            # on a name nothing generates any more
            f"Speed{APP_VIEW_SUFFIX}",
            f"Speed{IMPL_SUFFIX}",
        ],
    )
    def test_no_rename_the_registry_mints_ends_in_a_reserved_suffix(self, bare_name: str) -> None:
        """``_reserve()`` has three rename shapes; none of them may be reserved.

        Every shape ends in the lowercase ``_app`` token and appends nothing but
        ``[a-z0-9_]``, while every writer-reserved suffix is a different word or
        differently cased, so the token spaces are disjoint by construction. The
        counter shapes are taken **from the generator**, so a fourth shape cannot be
        added without coming through this assertion. The fixed-name half is vacuous
        while :data:`_WRITER_RESERVED_NAMES` is empty.
        """
        # One layer throughout: rule 2 fires only for a collision inside one.
        registry = PathRegistry()
        registry.register("/P/A/" + bare_name, bare_name, "application_types")
        first = registry.register("/P/B/" + bare_name, bare_name, "application_types")
        second = registry.register("/P/C/" + bare_name, bare_name, "application_types")
        candidates = list(islice(registry._collision_candidates(bare_name, "/P/C/" + bare_name), 8))

        assert first == f"{bare_name}_app"
        assert second == f"{bare_name}_app_{snake_case('/P/C/' + bare_name)}"
        assert candidates[:3] == [first, second, f"{bare_name}_2_app"]
        for minted in (first, second, *candidates):
            assert minted not in _WRITER_RESERVED_NAMES
            for suffix in WRITER_RESERVED_SUFFIXES:
                assert not minted.endswith(suffix), (
                    f"the importer mints {minted!r}, which the writer reserves as {suffix!r}"
                )

    @pytest.mark.parametrize("suffix", [UNIT_SUFFIX, COMPU_SUFFIX, RANGE_SUFFIX], ids=repr)
    def test_each_application_type_form_is_unmintable_by_the_registry(self, suffix: str) -> None:
        """The three application-type forms are unmintable by the registry.

        ``_reserve()``'s shapes are lowercase and decimal, so none can carry a
        capital. The case does not rely on the forms being field-scoped: the scope
        is the writer's to change and the token disjointness is not.
        """
        assert suffix != RENAME_SUFFIX
        assert suffix.lower() != suffix, (
            f"the application-type suffix {suffix!r} must contain a capital: a fully lowercase suffix "
            "could be reached by _reserve()'s '_app_{lower_snake_package}' and '_{k}_app' forms"
        )
        assert snake_case("/Acme/Chassis/Types/Level") == snake_case("/Acme/Chassis/Types/Level").lower()

        registry = PathRegistry()
        registry.register("/P/A/Level", "Level", "application_types")
        for minted in islice(registry._collision_candidates("Level", "/P/B/Level"), 8):
            assert not minted.endswith(suffix), minted

    def test_the_init_constant_suffix_is_unmintable_by_the_registry(self) -> None:
        """The eighth form's ``_Init`` is unmintable by the registry: no shape carries a capital.

        Phase A mints into the *data type* namespace and the constant is a sibling
        of the *interfaces*, so this is a disjointness the two namespaces would hide
        rather than one they enforce.
        """
        assert INIT_CONSTANT_SUFFIX.lower() != INIT_CONSTANT_SUFFIX, (
            "the init-constant suffix must contain a capital: a fully lowercase suffix could be "
            "reached by _reserve()'s '_app_{lower_snake_package}' and '_{k}_app' forms"
        )
        registry = PathRegistry()
        registry.register("/P/A/Level", "Level", "application_types")
        candidates = list(islice(registry._collision_candidates("Level", "/P/B/Level"), 8))
        for minted in candidates:
            assert not minted.endswith(INIT_CONSTANT_SUFFIX), minted

    def test_the_package_segment_a_mint_carries_is_sanitized(self) -> None:
        """The one place an *unchecked* string reaches an emitted name.

        Nothing in SWCraft checks a package ``SHORT-NAME``, and rule 2's third
        candidate carries its characters into a data-type ``name`` and filename:
        unsanitized, ``/Acme/My Pkg-2/Foo`` minted ``Foo_app_my _pkg-2``, which
        ``check-model`` and ``generate arxml`` refuse. Needs a three-way collision.
        """
        registry = PathRegistry()
        registry.register("/Acme/A/Foo", "Foo", "application_types")
        registry.register("/Acme/B/Foo", "Foo", "application_types")

        minted = registry.register("/Acme/My Pkg-2/Foo", "Foo", "application_types")

        assert check_identifier(minted) is None, minted
        assert minted == "Foo_app_my__pkg_2"
        claimed = registry.claimed_names("application_types")
        assert all(check_identifier(name) is None for name in claimed), claimed


class TestARhapsodyImportProducesABuildableProject:
    """A real import of ``data_types.arxml`` fed back to the validator and the writer.

    The fixture declares ``DoorStateEnum`` as both an implementation type and an
    unrelated application enum (two layers, so both keep the name), and an
    implementation type literally named ``uint16_impl`` beside the base type
    ``uint16`` (an ordinary name, renamed by nothing).
    """

    @staticmethod
    def _imported(tmp_path: Path) -> tuple[Path, object]:
        return import_into_fresh_project(tmp_path, DATA_TYPES_FIXTURE)

    def test_the_fixture_really_exercises_the_same_name_pair_and_the_impl_name(self, tmp_path: Path) -> None:
        """Precondition: the fixture's same-name pair and its ``uint16_impl`` both reach the project."""
        model_root, _ = self._imported(tmp_path)

        # Keyed by directory, so the same-name pair is two entries rather than one
        # overwriting the other.
        names = {
            (directory.name, path.stem)
            for directory in (model_root / "data_types" / "implementation", model_root / "data_types" / "application")
            for path in directory.glob("*.yaml")
        }

        assert ("implementation", "DoorStateEnum") in names, "the implementation type keeps the bare name"
        assert ("application", "DoorStateEnum") in names, "the application type keeps the bare name too"
        assert not any(name == "DoorStateEnum_app" for _, name in names), "nothing is renamed"
        names = {name for _, name in names}
        # `uint16_impl` is an ordinary name: phase B leaves it alone.
        assert f"uint16{IMPL_SUFFIX}" in names
        assert f"uint16{IMPL_SUFFIX}{RENAME_SUFFIX}" not in names

    def test_the_source_declared_clash_survives_a_mapping_only_call(self, tmp_path: Path) -> None:
        """``map_data_types()``, which ``import component`` reuses, hands back the unreconciled name.

        Otherwise the rename policy has leaked into the shared pipeline and the
        fail-closed component import has become a renaming one.
        """
        data_types, _registry, _skips = map_data_types(read_arxml(str(DATA_TYPES_FIXTURE)), elements=[])

        assert f"uint16{IMPL_SUFFIX}" in {dt.name for dt in data_types}

    def test_the_imported_project_is_not_refused_by_check_model(self, tmp_path: Path) -> None:
        """The import's own output, plus what an import never supplies, passes ``check-model``.

        An ARXML export carries no processor for ``hardware/`` and the importer writes
        no root composition here, so both are declared, as a modeller would, and what
        this case reports is the imported content.
        """
        model_root, _ = self._imported(tmp_path)
        write_processor(model_root)
        write_root_composition(model_root, sorted(swc.name for swc in read_swc_model(str(model_root))))

        issues = check_cross_layer_consistency(str(model_root)).issues

        assert issues == [], issues

    def test_the_imported_project_generates(self, tmp_path: Path) -> None:
        """``generate_arxml`` over exactly what the importer wrote."""
        model_root, _ = self._imported(tmp_path)

        output = generate_arxml(str(model_root), str(tmp_path / "out.arxml"))

        text = Path(output).read_text(encoding="utf-8")
        # The same-name pair is two elements under one name, one per layer's package.
        assert "<SHORT-NAME>DoorStateEnum_app</SHORT-NAME>" not in text
        assert text.count("<SHORT-NAME>DoorStateEnum</SHORT-NAME>") == 2

    def test_every_emitted_short_name_is_unique_within_its_parent(self, tmp_path: Path) -> None:
        """Keeping both names produced no ARXML collision.

        Uniqueness is asked of each package's ``ELEMENTS`` and sub-packages, which
        is where ``[constr_2508]`` asks it -- never of the whole document.
        """
        model_root, _ = self._imported(tmp_path)

        tree = ET.parse(generate_arxml(str(model_root), str(tmp_path / "out.arxml")))
        duplicates = []
        for parent in tree.iter():
            if parent.tag.rsplit("}", 1)[-1] not in {"ELEMENTS", "AR-PACKAGES"}:
                continue
            names = [child.findtext("{*}SHORT-NAME") for child in parent]
            duplicates.extend(sorted({name for name in names if names.count(name) > 1}))
        assert duplicates == [], duplicates

    def test_an_impl_named_type_keeps_its_name_and_the_reference_to_it_names_it(self, tmp_path: Path) -> None:
        """The ``uint16_impl`` type keeps its name, and the reference type over it names it.

        The rename-follow promise lives in :class:`TestAReferenceToARenamedTypeFollowsTheRename`.
        """
        model_root, _ = self._imported(tmp_path)

        reference = yaml.safe_load(
            (model_element_path(model_root, "WheelTravelRange_impl", kind="reference_type")).read_text(encoding="utf-8")
        )
        kept = yaml.safe_load(
            (model_element_path(model_root, f"uint16{IMPL_SUFFIX}", kind="value_type")).read_text(encoding="utf-8")
        )

        assert (reference["kind"], reference["base"]) == ("reference_type", f"uint16{IMPL_SUFFIX}")
        assert kept["name"] == f"uint16{IMPL_SUFFIX}"
        stale = [
            path.name
            for path in sorted(model_root.rglob("*.yaml"), key=lambda path: path.as_posix())
            if f"uint16{IMPL_SUFFIX}{RENAME_SUFFIX}" in path.read_text(encoding="utf-8")
        ]
        assert stale == []

    def test_the_import_report_claims_no_rename(self, tmp_path: Path) -> None:
        """The import report claims no rename: neither the ``_impl`` nor the same-name pair moves."""
        _, report = self._imported(tmp_path)

        rendered = report.render()

        assert report.rename_lines == [], report.rename_lines
        assert "DoorStateEnum_app" not in rendered
        assert not any(f"uint16{IMPL_SUFFIX} ->" in line for line in report.rename_lines)
        assert "IMPLEMENTATION-DATA-TYPE auto-generated for 'uint16'" not in rendered


def _renamed_types_export() -> str:
    """An export in which phase B renames one implementation type and leaves two alone.

    A generated form collides inside its owner's package only, so a base type is
    never renamed and an implementation type collides only with a bounded value
    type's ``{x}_Range``. ``Raw_CompuMethod`` (a base type) and ``Speed_CompuMethod``
    (a value type) sit outside the enum's package and are kept; ``Ratio_Range``
    sits beside the bounded value type ``Ratio`` and moves. Each type is named by
    the one reference that can name it. The compu methods are named ``…Scale`` so
    nothing depends on a COMPU-METHOD *element* being invisible to the data-type
    namespace.
    """

    def base(name: str) -> str:
        return (
            f"<SW-BASE-TYPE><SHORT-NAME>{name}</SHORT-NAME><CATEGORY>FIXED_LENGTH</CATEGORY>"
            "<BASE-TYPE-SIZE>8</BASE-TYPE-SIZE><BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>"
            "<NATIVE-DECLARATION>uint8</NATIVE-DECLARATION></SW-BASE-TYPE>"
        )

    def implementation(name: str, category: str, ref: str) -> str:
        return (
            f"<IMPLEMENTATION-DATA-TYPE><SHORT-NAME>{name}</SHORT-NAME><CATEGORY>{category}</CATEGORY>"
            "<SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS><SW-DATA-DEF-PROPS-CONDITIONAL>"
            f"{ref}</SW-DATA-DEF-PROPS-CONDITIONAL></SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>"
            "</IMPLEMENTATION-DATA-TYPE>"
        )

    def value(name: str, base_name: str, constr: str = "") -> str:
        constr_ref = f'<DATA-CONSTR-REF DEST="DATA-CONSTR">/Pkg/Types/{constr}</DATA-CONSTR-REF>' if constr else ""
        return implementation(
            name, "VALUE", f'<BASE-TYPE-REF DEST="SW-BASE-TYPE">/Pkg/Types/{base_name}</BASE-TYPE-REF>{constr_ref}'
        )

    def data_constr(name: str) -> str:
        return (
            f"<DATA-CONSTR><SHORT-NAME>{name}</SHORT-NAME><DATA-CONSTR-RULES><DATA-CONSTR-RULE>"
            '<INTERNAL-CONSTRS><LOWER-LIMIT INTERVAL-TYPE="CLOSED">0</LOWER-LIMIT>'
            '<UPPER-LIMIT INTERVAL-TYPE="CLOSED">100</UPPER-LIMIT></INTERNAL-CONSTRS>'
            "</DATA-CONSTR-RULE></DATA-CONSTR-RULES></DATA-CONSTR>"
        )

    def reference(name: str, target: str) -> str:
        ref = (
            '<IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">'
            f"/Pkg/Types/{target}</IMPLEMENTATION-DATA-TYPE-REF>"
        )
        return implementation(name, "TYPE_REFERENCE", ref)

    def compu_method(name: str) -> str:
        return (
            f"<COMPU-METHOD><SHORT-NAME>{name}</SHORT-NAME><CATEGORY>TEXTTABLE</CATEGORY>"
            "<COMPU-INTERNAL-TO-PHYS><COMPU-SCALES><COMPU-SCALE>"
            '<LOWER-LIMIT INTERVAL-TYPE="CLOSED">0</LOWER-LIMIT>'
            '<UPPER-LIMIT INTERVAL-TYPE="CLOSED">0</UPPER-LIMIT>'
            "<COMPU-CONST><VT>OFF</VT></COMPU-CONST></COMPU-SCALE><COMPU-SCALE>"
            '<LOWER-LIMIT INTERVAL-TYPE="CLOSED">1</LOWER-LIMIT>'
            '<UPPER-LIMIT INTERVAL-TYPE="CLOSED">1</UPPER-LIMIT>'
            "<COMPU-CONST><VT>ON</VT></COMPU-CONST></COMPU-SCALE>"
            "</COMPU-SCALES></COMPU-INTERNAL-TO-PHYS></COMPU-METHOD>"
        )

    def enum(name: str, method: str) -> str:
        return (
            f"<APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>{name}</SHORT-NAME><CATEGORY>VALUE</CATEGORY>"
            "<SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS><SW-DATA-DEF-PROPS-CONDITIONAL>"
            f'<COMPU-METHOD-REF DEST="COMPU-METHOD">/Pkg/Types/{method}</COMPU-METHOD-REF>'
            "</SW-DATA-DEF-PROPS-CONDITIONAL></SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>"
            "</APPLICATION-PRIMITIVE-DATA-TYPE>"
        )

    elements = "".join(
        (
            base("uint8"),
            compu_method("RawScale"),
            enum("Raw", "RawScale"),
            base(f"Raw{COMPU_METHOD_SUFFIX}"),
            value("Counter", f"Raw{COMPU_METHOD_SUFFIX}"),
            compu_method("SpeedScale"),
            enum("Speed", "SpeedScale"),
            value(f"Speed{COMPU_METHOD_SUFFIX}", "uint8"),
            reference("SpeedRef", f"Speed{COMPU_METHOD_SUFFIX}"),
            data_constr("RatioLimits"),
            value("Ratio", "uint8", "RatioLimits"),
            value(f"Ratio{RANGE_SUFFIX}", "uint8"),
            reference("RatioRef", f"Ratio{RANGE_SUFFIX}"),
        )
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">'
        "<AR-PACKAGES><AR-PACKAGE><SHORT-NAME>Pkg</SHORT-NAME><AR-PACKAGES>"
        f"<AR-PACKAGE><SHORT-NAME>Types</SHORT-NAME><ELEMENTS>{elements}</ELEMENTS></AR-PACKAGE>"
        "</AR-PACKAGES></AR-PACKAGE></AR-PACKAGES></AUTOSAR>"
    )


class TestAReferenceToARenamedTypeFollowsTheRename:
    """A reference type's ``base`` naming a renamed implementation type follows the rename, end to end.

    A value type's ``base`` names a base type, which no generated form collides
    with, so that half is the acceptance that the base type keeps its name.
    """

    @staticmethod
    def _imported(tmp_path: Path) -> tuple[Path, object]:
        source = tmp_path / "renamed_types.arxml"
        source.write_text(_renamed_types_export(), encoding="utf-8", newline="\n")
        return import_into_fresh_project(tmp_path, source)

    def test_the_export_renames_exactly_the_same_package_collision(self, tmp_path: Path) -> None:
        """Precondition: the export renames exactly one type and keeps the other two."""
        model_root, report = self._imported(tmp_path)

        names = {dt.name for dt in read_data_types(str(model_root))}
        base_names = {dt.name for dt in read_layer(str(model_root), "base_types")}

        assert f"Ratio{RANGE_SUFFIX}{RENAME_SUFFIX}" in names
        assert f"Ratio{RANGE_SUFFIX}" not in names
        assert f"Raw{COMPU_METHOD_SUFFIX}" in base_names
        assert f"Speed{COMPU_METHOD_SUFFIX}" in names
        assert len([line for line in report.rename_lines if RANGE_SUFFIX in line]) == 1
        assert [line for line in report.rename_lines if COMPU_METHOD_SUFFIX in line] == []

    def test_a_value_types_base_keeps_naming_a_base_type_no_form_collides_with(self, tmp_path: Path) -> None:
        """A value type's ``base`` keeps naming a base type: the enum's form lies in another package."""
        model_root, _ = self._imported(tmp_path)

        by_name = {dt.name: without_uuids(dt) for dt in read_data_types(str(model_root))}

        assert by_name["Counter"] == ValueDataType(name="Counter", kind="value_type", base=f"Raw{COMPU_METHOD_SUFFIX}")

    def test_a_reference_types_base_follows_a_renamed_implementation_type(self, tmp_path: Path) -> None:
        model_root, _ = self._imported(tmp_path)

        by_name = {dt.name: without_uuids(dt) for dt in read_data_types(str(model_root))}

        assert by_name["RatioRef"] == ReferenceDataType(
            name="RatioRef", kind="reference_type", base=f"Ratio{RANGE_SUFFIX}{RENAME_SUFFIX}"
        )
        assert by_name["SpeedRef"] == ReferenceDataType(
            name="SpeedRef", kind="reference_type", base=f"Speed{COMPU_METHOD_SUFFIX}"
        )

    def test_no_data_type_reference_is_left_dangling(self, tmp_path: Path) -> None:
        model_root, _ = self._imported(tmp_path)

        records = check_cross_layer_consistency(str(model_root)).records

        assert [record.rule for record in records if record.rule.startswith("data-type.")] == []


# ---------------------------------------------------------------------------
# Phase B: the importer reconciles with the writer's reserved names
#
# Phase A (`PathRegistry._reserve()`) resolves bare-name collisions while the
# mapping passes walk paths. Phase B resolves collisions with the names the
# WRITER reserves, which phase A structurally cannot see: the reservations are
# kind-scoped and the registry is handed one path at a time. The unit cases
# below drive `reconcile_reserved_names()` directly because that is where the
# rules live; the end-to-end shapes go through `run_import()`.
# ---------------------------------------------------------------------------


#: Four declarations of one bare name in four packages whose immediate parent
#: segment snake-cases identically. The implementation declaration is in a layer
#: of its own, so the three application ones use the named candidates and the
#: counter is pinned on the registry alone; the shape proves there is no rule-3
#: refusal to reach.
def _four_way_collision_arxml() -> str:
    """One ``SHORT-NAME`` declared four times, by four different KINDS.

    Cross-kind on purpose: two declarations of one name in one kind merge into one
    element, and rule 2 never runs. The implementation ``X`` is in a layer of its
    own and keeps its name; the three application declarations share one layer, so
    rule 2 gives ``X``, ``X_app``, ``X_app_types``. The ``SW-BASE-TYPE`` has a name
    of its own, and the record's and array's members are typed by the application
    primitive ``Level``, because an implementation type is no member's type. Every
    declaration sits under a package named ``Types``, so one layer shares one
    candidate sequence.
    """
    elements = {
        "A": (
            "<SW-BASE-TYPE><SHORT-NAME>Octet</SHORT-NAME><CATEGORY>FIXED_LENGTH</CATEGORY>"
            "<BASE-TYPE-SIZE>8</BASE-TYPE-SIZE><BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>"
            "<NATIVE-DECLARATION>uint8</NATIVE-DECLARATION></SW-BASE-TYPE>"
        ),
        "B": (
            "<IMPLEMENTATION-DATA-TYPE><SHORT-NAME>X</SHORT-NAME><CATEGORY>VALUE</CATEGORY>"
            "<SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS><SW-DATA-DEF-PROPS-CONDITIONAL>"
            '<BASE-TYPE-REF DEST="SW-BASE-TYPE">/A/Types/Octet</BASE-TYPE-REF>'
            "</SW-DATA-DEF-PROPS-CONDITIONAL></SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>"
            "</IMPLEMENTATION-DATA-TYPE>"
        ),
        "C": (
            "<APPLICATION-RECORD-DATA-TYPE><SHORT-NAME>X</SHORT-NAME><CATEGORY>STRUCTURE</CATEGORY>"
            "<ELEMENTS><APPLICATION-RECORD-ELEMENT><SHORT-NAME>f</SHORT-NAME><CATEGORY>VALUE</CATEGORY>"
            '<TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/F/Types/Level</TYPE-TREF>'
            "</APPLICATION-RECORD-ELEMENT></ELEMENTS></APPLICATION-RECORD-DATA-TYPE>"
        ),
        "D": (
            "<APPLICATION-ARRAY-DATA-TYPE><SHORT-NAME>X</SHORT-NAME><CATEGORY>ARRAY</CATEGORY>"
            "<ELEMENT><SHORT-NAME>e</SHORT-NAME><CATEGORY>VALUE</CATEGORY>"
            '<TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/F/Types/Level</TYPE-TREF>'
            "<MAX-NUMBER-OF-ELEMENTS>4</MAX-NUMBER-OF-ELEMENTS></ELEMENT>"
            "</APPLICATION-ARRAY-DATA-TYPE>"
        ),
        "E": (
            "<COMPU-METHOD><SHORT-NAME>X_CompuMethod</SHORT-NAME><CATEGORY>TEXTTABLE</CATEGORY>"
            "<COMPU-INTERNAL-TO-PHYS><COMPU-SCALES><COMPU-SCALE>"
            '<LOWER-LIMIT INTERVAL-TYPE="CLOSED">0</LOWER-LIMIT>'
            '<UPPER-LIMIT INTERVAL-TYPE="CLOSED">0</UPPER-LIMIT>'
            "<COMPU-CONST><VT>OFF</VT></COMPU-CONST></COMPU-SCALE><COMPU-SCALE>"
            '<LOWER-LIMIT INTERVAL-TYPE="CLOSED">1</LOWER-LIMIT>'
            '<UPPER-LIMIT INTERVAL-TYPE="CLOSED">1</UPPER-LIMIT>'
            "<COMPU-CONST><VT>ON</VT></COMPU-CONST></COMPU-SCALE>"
            "</COMPU-SCALES></COMPU-INTERNAL-TO-PHYS></COMPU-METHOD>"
            "<APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>X</SHORT-NAME><CATEGORY>VALUE</CATEGORY>"
            "<SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS><SW-DATA-DEF-PROPS-CONDITIONAL>"
            '<COMPU-METHOD-REF DEST="COMPU-METHOD">/E/Types/X_CompuMethod</COMPU-METHOD-REF>'
            "</SW-DATA-DEF-PROPS-CONDITIONAL></SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>"
            "</APPLICATION-PRIMITIVE-DATA-TYPE>"
        ),
        # The record's field and the array's element type: an application type,
        # since the importer skips a member typed by an implementation type.
        "F": (
            "<APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>Level</SHORT-NAME><CATEGORY>VALUE</CATEGORY>"
            "</APPLICATION-PRIMITIVE-DATA-TYPE>"
        ),
    }
    packages = "".join(
        f"<AR-PACKAGE><SHORT-NAME>{group}</SHORT-NAME><AR-PACKAGES>"
        f"<AR-PACKAGE><SHORT-NAME>Types</SHORT-NAME><ELEMENTS>{element}</ELEMENTS></AR-PACKAGE>"
        "</AR-PACKAGES></AR-PACKAGE>"
        for group, element in elements.items()
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">'
        f"<AR-PACKAGES>{packages}</AR-PACKAGES></AUTOSAR>"
    )


def _by_name(data_types: list, name: str):
    return next(dt for dt in data_types if dt.name == name)


def _primitive(name: str) -> BaseDataType:
    return BaseDataType(name=name, kind="base_type", size=8, encoding="NONE", native_declaration="uint8")


def _alias(name: str, base: str) -> ValueDataType:
    return ValueDataType(name=name, kind="value_type", base=base)


def _reference(name: str, base: str) -> ReferenceDataType:
    return ReferenceDataType(name=name, kind="reference_type", base=base)


def _record(name: str, field_type: str) -> RecordDataType:
    return RecordDataType(name=name, kind="record", fields=[RecordField(name="f", type=field_type)])


def _array(name: str, element_type: str) -> ArrayDataType:
    return ArrayDataType(name=name, kind="array", element_type=element_type, length=4)


def _imported_swc(name: str) -> ImportedSwc:
    return ImportedSwc(swc=SWComponent(name=name, type="application"), group="Components", path=f"/Pkg/{name}")


def _names(reconciled) -> set[str]:
    return {dt.name for dt in reconciled.data_types}


class TestTheKindScopedRulesPhaseBCanFinallyEvaluate:
    """The reservations are kind-scoped, and that is the load-bearing part.

    ``_reserve()`` sees a bare name and a path — never a kind, never the final
    set — so these rules are only evaluable after mapping. A pass that ignored
    the kind would rename names generation accepts; one that kept renaming for a
    *retired* form would do the same. Both are pinned against
    :data:`RESERVED_DATA_TYPE_RULES` as the writer states it. The three
    application-type forms are not kind-scoped (``reserved_data_type_names`` reads
    them per declared field); their end-to-end shape is
    ``test_arxml_import_application_types.py``'s and
    :class:`TestAPhaseBRenameBesideAnImportedApplicationType`.
    """

    def test_impl_conflicts_with_no_base_since_the_twin_is_retired(self) -> None:
        """The retired ``_impl`` form is reserved beside no kind."""
        assert not reserved_data_type_names({"x": _primitive("x"), f"x{IMPL_SUFFIX}": _primitive(f"x{IMPL_SUFFIX}")})

        assert not reserved_data_type_names(
            {"x": enum_data_type("x"), f"x{IMPL_SUFFIX}": _primitive(f"x{IMPL_SUFFIX}")}
        )

    def test_compu_method_conflicts_only_when_the_base_is_an_enum(self) -> None:
        """``{x}_CompuMethod`` is reserved beside an enum only.

        The occupant is a record, of the enum's own package: a form collides inside
        its owner's package only.
        """
        suffixed = f"x{COMPU_METHOD_SUFFIX}"

        assert reserved_data_type_names({"x": enum_data_type("x"), suffixed: _record(suffixed, "u8")})

        assert not reserved_data_type_names({"x": _primitive("x"), suffixed: _record(suffixed, "u8")})

    @pytest.mark.parametrize(
        "base",
        [_primitive("x"), _alias("x", "u8"), _reference("x", "u8")],
        ids=["base_type", "value_type", "reference_type"],
    )
    def test_the_retired_application_view_conflicts_with_nothing(self, base) -> None:
        """The retired ``{x}_AppView`` is an ordinary name beside every kind, the base type included."""
        suffixed = f"x{APP_VIEW_SUFFIX}"

        reserved = reserved_data_type_names({"x": base, suffixed: _primitive(suffixed)})

        assert reserved == {}

    def test_a_same_named_type_of_another_kind_is_not_touched(self) -> None:
        """A record gets no computation method, so ``Pose_T_CompuMethod`` is legal."""
        suffixed = f"Pose_T{COMPU_METHOD_SUFFIX}"

        reserved = reserved_data_type_names({"Pose_T": _record("Pose_T", "u8"), suffixed: _primitive(suffixed)})

        assert reserved == {}

    def test_the_kind_scope_is_read_from_the_writer_not_restated(self) -> None:
        """Every rule the writer publishes is one this pass evaluates.

        The occupant is of the owner's own kind, so of its package: a form collides
        inside its owner's package only.
        """
        for suffix, _element, kinds in RESERVED_DATA_TYPE_RULES:
            base = {
                BaseDataType: _primitive,
                ValueDataType: _alias,
                EnumDataType: enum_data_type,
                ReferenceDataType: _reference,
            }
            builder = base[kinds[0]]

            def build(name: str, builder=builder, kind=kinds[0]):
                return builder(name, "u8") if kind in (ValueDataType, ReferenceDataType) else builder(name)

            reserved = reserved_data_type_names({"x": build("x"), f"x{suffix}": build(f"x{suffix}")})

            assert f"x{suffix}" in reserved, f"the {suffix!r} rule is not evaluated by phase B"


#: The export :func:`_export_with_a_declared_unit_name` writes. A module-level
#: literal rather than an inline string, so the XML is not indented inside a
#: function body and every ``SHORT-NAME`` reads as it will be parsed.
_DECLARED_UNIT_NAME_EXPORT = """<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <ELEMENTS>
        <SW-BASE-TYPE>
          <SHORT-NAME>Word</SHORT-NAME>
          <CATEGORY>FIXED_LENGTH</CATEGORY>
          <BASE-TYPE-SIZE>16</BASE-TYPE-SIZE>
          <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
          <NATIVE-DECLARATION>uint16</NATIVE-DECLARATION>
        </SW-BASE-TYPE>
        <IMPLEMENTATION-DATA-TYPE>
          <SHORT-NAME>SpeedRaw</SHORT-NAME>
          <CATEGORY>VALUE</CATEGORY>
          <SW-DATA-DEF-PROPS>
            <SW-DATA-DEF-PROPS-VARIANTS>
              <SW-DATA-DEF-PROPS-CONDITIONAL>
                <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/Word</BASE-TYPE-REF>
              </SW-DATA-DEF-PROPS-CONDITIONAL>
            </SW-DATA-DEF-PROPS-VARIANTS>
          </SW-DATA-DEF-PROPS>
        </IMPLEMENTATION-DATA-TYPE>
        <UNIT>
          <SHORT-NAME>SpeedUnit</SHORT-NAME>
          <DISPLAY-NAME>km/h</DISPLAY-NAME>
          <FACTOR-SI-TO-UNIT>1</FACTOR-SI-TO-UNIT>
        </UNIT>
        <APPLICATION-PRIMITIVE-DATA-TYPE>
          <SHORT-NAME>Speed</SHORT-NAME>
          <CATEGORY>VALUE</CATEGORY>
          <SW-DATA-DEF-PROPS>
            <SW-DATA-DEF-PROPS-VARIANTS>
              <SW-DATA-DEF-PROPS-CONDITIONAL>
                <UNIT-REF DEST="UNIT">/Acme/SpeedUnit</UNIT-REF>
              </SW-DATA-DEF-PROPS-CONDITIONAL>
            </SW-DATA-DEF-PROPS-VARIANTS>
          </SW-DATA-DEF-PROPS>
        </APPLICATION-PRIMITIVE-DATA-TYPE>
        <APPLICATION-PRIMITIVE-DATA-TYPE>
          <SHORT-NAME>Speed_Unit</SHORT-NAME>
          <CATEGORY>VALUE</CATEGORY>
        </APPLICATION-PRIMITIVE-DATA-TYPE>
        <DATA-TYPE-MAPPING-SET>
          <SHORT-NAME>TypeMaps</SHORT-NAME>
          <DATA-TYPE-MAPS>
            <DATA-TYPE-MAP>
              <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/Speed\
</APPLICATION-DATA-TYPE-REF>
              <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/SpeedRaw\
</IMPLEMENTATION-DATA-TYPE-REF>
            </DATA-TYPE-MAP>
            <DATA-TYPE-MAP>
              <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/Speed_Unit\
</APPLICATION-DATA-TYPE-REF>
              <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/SpeedRaw\
</IMPLEMENTATION-DATA-TYPE-REF>
            </DATA-TYPE-MAP>
          </DATA-TYPE-MAPS>
        </DATA-TYPE-MAPPING-SET>
        <SENDER-RECEIVER-INTERFACE>
          <SHORT-NAME>ISpeed</SHORT-NAME>
          <IS-SERVICE>false</IS-SERVICE>
          <DATA-ELEMENTS>
            <VARIABLE-DATA-PROTOTYPE>
              <SHORT-NAME>speed</SHORT-NAME>
              <TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/Speed</TYPE-TREF>
            </VARIABLE-DATA-PROTOTYPE>
          </DATA-ELEMENTS>
        </SENDER-RECEIVER-INTERFACE>
        <APPLICATION-SW-COMPONENT-TYPE>
          <SHORT-NAME>SpeedSwc</SHORT-NAME>
          <PORTS>
            <P-PORT-PROTOTYPE>
              <SHORT-NAME>pSpeed</SHORT-NAME>
              <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/ISpeed</PROVIDED-INTERFACE-TREF>
            </P-PORT-PROTOTYPE>
          </PORTS>
          <INTERNAL-BEHAVIORS>
            <SWC-INTERNAL-BEHAVIOR>
              <SHORT-NAME>SpeedSwc_InternalBehavior</SHORT-NAME>
              <DATA-TYPE-MAPPING-REFS>
                <DATA-TYPE-MAPPING-REF DEST="DATA-TYPE-MAPPING-SET">/Acme/TypeMaps</DATA-TYPE-MAPPING-REF>
              </DATA-TYPE-MAPPING-REFS>
            </SWC-INTERNAL-BEHAVIOR>
          </INTERNAL-BEHAVIORS>
        </APPLICATION-SW-COMPONENT-TYPE>
      </ELEMENTS>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""


def _export_with_a_declared_unit_name(tmp_path):
    """Write an export declaring ``Speed`` with a ``UNIT-REF`` beside an application type ``Speed_Unit``.

    Both map to ``SpeedRaw`` in a ``DATA-TYPE-MAPPING-SET``, whose application side
    has to follow the rename. Inline rather than in ``fixtures/arxml_import_shapes/``,
    whose corpus is pinned as a set against its directory listing.
    """
    source = tmp_path / "declared_unit_name.arxml"
    source.write_text(_DECLARED_UNIT_NAME_EXPORT, encoding="utf-8", newline="\n")
    return source


class TestAPhaseBRenameBesideAnImportedApplicationType:
    """The field-scoped forms, end to end: a declared ``Speed_Unit`` beside a ``Speed`` with a unit.

    The writer mints ``Speed_Unit`` for that application type, so phase B moves the
    **derived** side to ``Speed_Unit_app``, and **every reference follows it** --
    including the ``mapping_sets/`` element's, or ``check-model`` reports
    ``rule:mapping-set.unknown-implementation`` and ``generate arxml`` refuses the
    project a clean import wrote.
    """

    @staticmethod
    def _imported(tmp_path):
        return import_into_fresh_project(tmp_path, _export_with_a_declared_unit_name(tmp_path))

    def test_the_declared_unit_name_moves_and_the_references_follow(self, tmp_path: Path) -> None:
        model_root, _report = self._imported(tmp_path)

        names = {
            path.stem
            for directory in (model_root / "data_types" / "implementation", model_root / "data_types" / "application")
            for path in directory.glob("*.yaml")
        }
        assert names == {"SpeedRaw", "Speed", f"Speed{UNIT_SUFFIX}{RENAME_SUFFIX}"}
        assert {path.stem for path in (model_root / "data_types" / "base").glob("*.yaml")} == {"Word"}

        mapping_set = yaml.safe_load(
            (model_element_path(model_root, "TypeMaps", layer="mapping_sets")).read_text(encoding="utf-8")
        )
        assert mapping_set["maps"] == [
            {"application": "Speed", "implementation": "SpeedRaw"},
            {"application": f"Speed{UNIT_SUFFIX}{RENAME_SUFFIX}", "implementation": "SpeedRaw"},
        ]

    def test_the_written_project_carries_no_unresolved_mapping_reference(self, tmp_path: Path) -> None:
        """The import leaves a project the gate does not report for a name it moved."""
        model_root, _report = self._imported(tmp_path)

        issues = check_cross_layer_consistency(str(model_root)).issues

        assert [issue for issue in issues if "mapping set" in issue.lower()] == [], issues

    def test_the_rename_is_reported(self, tmp_path: Path) -> None:
        _imported_root, report = self._imported(tmp_path)

        assert f"Speed{UNIT_SUFFIX}{RENAME_SUFFIX}" in report.render()


class TestTheFixedReservedNamesADataTypeOnlyPassWouldMiss:
    """The name that is schema-valid ARXML and unbuildable once imported.

    It lives in the **SWC** namespace, which a data-type-only pass never visits.
    The writer owns no fixed name any more; the *claimant* namespace covers a
    composition name (a composition and a component are siblings in
    ``/ComponentTypes``) and the *base* namespace does not, which the last two
    cases pin.
    """

    def test_the_retired_mapping_set_name_is_reserved_by_nothing(self) -> None:
        """``DataTypeMappingSet`` is reserved by nothing: the writer mints no mapping set name."""
        name = MAPPING_SET_NAME

        assert reserved_data_type_names({name: _primitive(name)}) == {}

    def test_an_implementation_named_sibling_is_reserved(self) -> None:
        assert reserved_swc_names({"A", f"A{IMPLEMENTATION_SUFFIX}"}, {"A"}, set()) == {
            f"A{IMPLEMENTATION_SUFFIX}": "collides with the SWC-IMPLEMENTATION auto-generated for 'A'"
        }

    def test_an_implementation_named_swc_alone_is_legal(self) -> None:
        """Only a collision once the base component is declared too."""
        assert reserved_swc_names({f"A{IMPLEMENTATION_SUFFIX}"}, set(), set()) == {}

    def test_the_internal_behavior_suffix_is_not_reserved(self) -> None:
        """Deliberately absent, and stated so a reader does not "fix" it.

        That element is nested inside its own component, so
        ``/ComponentTypes/B/B_InternalBehavior`` and a component named
        ``B_InternalBehavior`` are distinct AUTOSAR paths.
        """
        assert reserved_swc_names({"B", f"B{INTERNAL_BEHAVIOR_SUFFIX}"}, {"B"}, {"B"}) == {}

    def test_a_composition_is_a_claimant_and_never_a_base(self) -> None:
        """A composition emits no implementation, so ``A_Implementation`` beside it is ordinary.

        ``arxml_generation.model_checks.check_component_type_names``' base set holds no
        composition, so reserving it would rename a name generation accepts.
        """
        claimants = {"A", f"A{IMPLEMENTATION_SUFFIX}"}

        assert reserved_swc_names(claimants, set(), set()) == {}

    def test_an_external_stub_is_a_claimant_and_never_a_base(self) -> None:
        """``emit_swcs`` emits nothing at all for a stub, so it is no base either."""
        claimants = {"ForeignSwc", f"ForeignSwc{IMPLEMENTATION_SUFFIX}"}

        assert reserved_swc_names(claimants, set(), set()) == {}


class TestWhichSideOfTheCollisionMoves:
    """One test per row of the rename-target table.

    The element whose name is the *derived* form moves, because the base name is
    the one a reference is likely to use; renaming the base instead would be a
    silently different migration for every project.
    """

    def test_a_declared_impl_beside_a_base_type_moves_nothing(self) -> None:
        """A declared ``_impl`` beside a base type moves nothing: the form is retired."""
        derived = f"u16{IMPL_SUFFIX}"

        _registry, reconciled = reconcile_elements(data_types=[_primitive("u16"), _primitive(derived)])

        assert _names(reconciled) == {"u16", derived}

    def test_a_declared_compu_method_moves_and_the_enum_stays(self) -> None:
        derived = f"Mode{COMPU_METHOD_SUFFIX}"

        # An application type: a form collides inside its owner's package only, and
        # the enum's package is the application one.
        _registry, reconciled = reconcile_elements(data_types=[enum_data_type("Mode"), application_data_type(derived)])

        assert _names(reconciled) == {"Mode", f"{derived}{RENAME_SUFFIX}"}

    def test_a_declared_unit_name_moves_and_the_application_type_stays(self) -> None:
        """The field-scoped forms: ``Level`` declares a ``unit``, so the declared ``Level_Unit`` moves."""
        derived = f"Level{UNIT_SUFFIX}"

        # The occupant is an application type, of ``Level``'s own package: a form
        # collides inside its owner's package only.
        _registry, reconciled = reconcile_elements(
            data_types=[_primitive("u8"), application_data_type("Level", unit="mps"), application_data_type(derived)],
        )

        assert _names(reconciled) == {"u8", "Level", f"{derived}{RENAME_SUFFIX}"}

    def test_a_declared_unit_name_beside_a_type_that_declares_none_moves_nothing(self) -> None:
        """No ``unit``, no ``Level_Unit``: the declared name is ordinary and neither side moves."""
        derived = f"Level{UNIT_SUFFIX}"

        _registry, reconciled = reconcile_elements(
            data_types=[_primitive("u8"), application_data_type("Level"), _primitive(derived)],
        )

        assert _names(reconciled) == {"u8", "Level", derived}

    def test_a_declared_implementation_component_moves_and_the_base_swc_stays(self) -> None:
        derived = f"Brake{IMPLEMENTATION_SUFFIX}"

        _registry, reconciled = reconcile_elements(swcs=[_imported_swc("Brake"), _imported_swc(derived)])

        assert {imported.swc.name for imported in reconciled.swcs} == {"Brake", f"{derived}{RENAME_SUFFIX}"}

    def test_one_pass_renames_across_both_namespaces_at_once(self) -> None:
        """One reconcile carrying both namespaces' reservations moves both.

        Every row on either side is a *derived* form whose base stays put, so what
        the single-namespace cases above cannot show is that one pass reaches both.
        """
        data_derived = f"Mode{COMPU_METHOD_SUFFIX}"
        swc_derived = f"Brake{IMPLEMENTATION_SUFFIX}"

        _registry, reconciled = reconcile_elements(
            data_types=[enum_data_type("Mode"), application_data_type(data_derived)],
            swcs=[_imported_swc("Brake"), _imported_swc(swc_derived)],
        )

        assert _names(reconciled) == {"Mode", f"{data_derived}{RENAME_SUFFIX}"}
        assert {imported.swc.name for imported in reconciled.swcs} == {
            "Brake",
            f"{swc_derived}{RENAME_SUFFIX}",
        }


class TestEveryReferenceFollowsARenamedType:
    """The half a registry-only change would miss.

    The mapped model is a graph of Pydantic objects that reference each other
    **by emitted name**, so every referring shape is covered: one missed shape is
    a dangling reference `check_cross_layer_consistency` reports on a project the
    import just called successful.
    """

    def _renamed_impl(self) -> tuple[str, str]:
        """A derived form that still collides (``u16_CompuMethod`` beside the enum ``u16``), and its rename."""
        return f"u16{COMPU_METHOD_SUFFIX}", f"u16{COMPU_METHOD_SUFFIX}{RENAME_SUFFIX}"

    def test_an_alias_base_names_a_base_type_no_form_collides_with(self) -> None:
        """A value type's ``base`` names a base type, which no generated form collides with: nothing moves."""
        old, _new = self._renamed_impl()
        data_types = [enum_data_type("u16"), _primitive(old), _alias("Level", old)]

        _registry, reconciled = reconcile_elements(data_types=list(data_types))

        assert reconciled.data_types == data_types

    @pytest.mark.parametrize("renamed_kind", ["value_type", "reference_type"])
    def test_a_reference_type_base_follows(self, renamed_kind: str) -> None:
        """A reference type's ``base`` follows a renamed implementation type.

        ``{x}_Range`` beside the **bounded value type** ``x`` is the one form in the
        implementation package a value or reference type can collide with.
        """
        old = f"Speed{RANGE_SUFFIX}"
        new = f"{old}{RENAME_SUFFIX}"
        renamed = _alias(old, "u8") if renamed_kind == "value_type" else _reference(old, "Phys")
        bounded = ValueDataType(name="Speed", kind="value_type", base="u8", value_min=0, value_max=100)

        _registry, reconciled = reconcile_elements(
            data_types=[_primitive("u8"), _alias("Phys", "u8"), bounded, renamed, _reference("SpeedRef", old)]
        )

        assert new in _names(reconciled)
        assert _by_name(reconciled.data_types, "SpeedRef").base == new

    def test_a_record_field_type_follows(self) -> None:
        old, new = self._renamed_impl()

        _registry, reconciled = reconcile_elements(
            data_types=[enum_data_type("u16"), application_data_type(old), _record("Pose", old)]
        )

        assert [f.type for f in _by_name(reconciled.data_types, "Pose").fields] == [new]

    def test_an_array_element_type_follows(self) -> None:
        old, new = self._renamed_impl()

        _registry, reconciled = reconcile_elements(
            data_types=[enum_data_type("u16"), application_data_type(old), _array("Buf", old)]
        )

        assert _by_name(reconciled.data_types, "Buf").element_type == new

    def test_a_sender_receiver_data_element_type_follows(self) -> None:
        """The element names the renamed application type by ``application_type``, which follows.

        A rename rewrites only the references whose field targets the renamed type's layer.
        """
        old, new = self._renamed_impl()
        iface = SRInterface(
            name="ISpeed", kind="sender_receiver", data_elements=[DataElement(name="v", application_type=old)]
        )

        _registry, reconciled = reconcile_elements(
            data_types=[enum_data_type("u16"), application_data_type(old)], interfaces=[iface]
        )

        assert [element.application_type for element in reconciled.interfaces[0].data_elements] == [new]

    def test_a_client_server_operation_argument_type_follows(self) -> None:
        """Named by ``application_type``, as the data element above is."""
        old, new = self._renamed_impl()
        iface = CSInterface(
            name="IDiag",
            kind="client_server",
            operations=[
                CSOperation(name="read", arguments=[CSArgument(name="out", direction="out", application_type=old)])
            ],
        )

        _registry, reconciled = reconcile_elements(
            data_types=[enum_data_type("u16"), application_data_type(old)], interfaces=[iface]
        )

        assert [arg.application_type for arg in reconciled.interfaces[0].operations[0].arguments] == [new]

    def test_the_registrys_own_name_sets_follow(self) -> None:
        """Both structures follow, not just the map.

        A stale ``_used_names`` entry would let a later mint hand the freed name out a second time."""
        old, new = self._renamed_impl()

        registry, _reconciled = reconcile_elements(data_types=[enum_data_type("u16"), application_data_type(old)])

        assert registry.resolve(f"/Pkg/Types/{old}") == new
        assert new in registry.claimed_names("application_types")
        assert old not in registry.claimed_names("application_types")

    def test_a_conforming_model_is_returned_untouched(self) -> None:
        """The normal case: nothing collides, nothing is rewritten."""
        data_types = [_primitive("u16"), _alias("Level", "u16")]

        _registry, reconciled = reconcile_elements(data_types=list(data_types))

        assert reconciled.data_types == data_types


class TestEverythingFollowsARenamedSwc:
    """A component name is embedded in more places than a type name is."""

    @staticmethod
    def _connector(from_swc: str, to_swc: str) -> Connector:
        return Connector(
            name="Assembly1",
            **{"from": ConnectorEndpoint(swc=from_swc, port="pOut")},
            to=ConnectorEndpoint(swc=to_swc, port="rIn"),
            composition="Root",
        )

    def test_the_connector_endpoints_follow_and_the_name_does_not_move(self) -> None:
        """A component rename re-points the connector's endpoints and leaves its name where it was.

        The connector's ``SHORT-NAME`` is the export's own."""
        derived = f"Brake{IMPLEMENTATION_SUFFIX}"
        renamed = f"{derived}{RENAME_SUFFIX}"

        _registry, reconciled = reconcile_elements(
            swcs=[_imported_swc("Brake"), _imported_swc(derived)],
            connectors=[self._connector("Brake", derived)],
        )

        connector = reconciled.connectors[0]
        assert connector.to.swc == renamed
        assert connector.name == "Assembly1"
        assert connector.composition == "Root"

    def test_a_composition_member_naming_the_renamed_component_follows(self) -> None:
        """A composition member naming the renamed component follows.

        Otherwise ``rule:composition.member-unknown-type`` reports it on the next ``check-model``."""
        derived = f"Brake{IMPLEMENTATION_SUFFIX}"
        renamed = f"{derived}{RENAME_SUFFIX}"
        composition = Composition(
            name="Root",
            title="Root",
            root=True,
            members=[
                CompositionMember(name="Brake_1", type="Brake"),
                CompositionMember(name="Impl_1", type=derived),
            ],
        )

        _registry, reconciled = reconcile_elements(
            swcs=[_imported_swc("Brake"), _imported_swc(derived)],
            compositions=[composition],
        )

        assert [m.type for m in reconciled.compositions[0].members] == ["Brake", renamed]

    def test_an_untouched_connector_is_returned_as_is(self) -> None:
        connector = self._connector("Brake", "Wheel")

        _registry, reconciled = reconcile_elements(
            swcs=[_imported_swc("Brake"), _imported_swc("Wheel")],
            connectors=[connector],
        )

        assert reconciled.connectors == [connector]


class TestARenameLeavesEverythingElseAlone:
    """With a real rename, the *unrelated* elements come back identical.

    The untouched-element cases elsewhere declare no reserved name, so the pass
    short-circuits before any rewriter runs; a rewriter that clobbered an
    unrelated element would be invisible there."""

    def test_an_unaffected_connector_is_the_same_object(self) -> None:
        derived = f"Brake{IMPLEMENTATION_SUFFIX}"
        untouched = TestEverythingFollowsARenamedSwc._connector("Wheel", "Hub")

        _registry, reconciled = reconcile_elements(
            swcs=[_imported_swc("Brake"), _imported_swc(derived), _imported_swc("Wheel"), _imported_swc("Hub")],
            connectors=[TestEverythingFollowsARenamedSwc._connector("Brake", derived), untouched],
        )

        assert reconciled.connectors[1] is untouched

    def test_an_unaffected_sender_receiver_interface_is_the_same_object(self) -> None:
        old = f"u16{COMPU_METHOD_SUFFIX}"  # an application type: same package as the enum
        # Both name application types, so by `application_type`.
        untouched = SRInterface(
            name="IOther", kind="sender_receiver", data_elements=[DataElement(name="v", application_type="u16")]
        )

        _registry, reconciled = reconcile_elements(
            data_types=[enum_data_type("u16"), application_data_type(old)],
            interfaces=[
                SRInterface(
                    name="ISpeed",
                    kind="sender_receiver",
                    data_elements=[DataElement(name="v", application_type=old)],
                ),
                untouched,
            ],
        )

        assert reconciled.interfaces[0].data_elements[0].application_type == f"{old}{RENAME_SUFFIX}"
        assert reconciled.interfaces[1] is untouched

    def test_an_unaffected_client_server_interface_is_the_same_object(self) -> None:
        old = f"u16{COMPU_METHOD_SUFFIX}"  # an application type: same package as the enum
        untouched = CSInterface(
            name="IOther",
            kind="client_server",
            operations=[
                CSOperation(name="read", arguments=[CSArgument(name="out", direction="out", application_type="u16")])
            ],
        )

        # Both name application types, so by `application_type`.
        _registry, reconciled = reconcile_elements(
            data_types=[enum_data_type("u16"), application_data_type(old)],
            interfaces=[
                CSInterface(
                    name="IDiag",
                    kind="client_server",
                    operations=[
                        CSOperation(name="r", arguments=[CSArgument(name="o", direction="out", application_type=old)])
                    ],
                ),
                untouched,
            ],
        )

        assert reconciled.interfaces[0].operations[0].arguments[0].application_type == f"{old}{RENAME_SUFFIX}"
        assert reconciled.interfaces[1] is untouched

    def test_a_data_type_sharing_a_renamed_swcs_name_is_left_alone(self) -> None:
        """A data type and an SWC may legally carry one name — separate layers.

        The SWC half reports its renames through ``registry.record_rename``, not
        ``registry.rename``: the latter re-points every **path** emitted under that
        name and frees it in the name set, which for a component (in no registry
        map) could only hit an unrelated data type.
        """
        derived = f"A{IMPLEMENTATION_SUFFIX}"
        registry = PathRegistry()

        registry, reconciled = reconcile_elements(
            data_types=[_primitive(derived)],
            swcs=[_imported_swc("A"), _imported_swc(derived)],
            registry=registry,
        )

        assert {swc.swc.name for swc in reconciled.swcs} == {"A", f"{derived}{RENAME_SUFFIX}"}
        assert _by_name(reconciled.data_types, derived).name == derived
        assert registry.resolve(f"/Pkg/Types/{derived}") == derived, "the data type's path must still resolve to it"
        assert derived in registry.claimed_names("base_types"), (
            "freeing a name still in use would let a later mint reuse it"
        )
        assert any(line.startswith(f"{derived} -> ") for line in registry.renames), (
            "the SWC rename must still reach the one rename category ImportReport renders"
        )


class TestTheFixedPointBound:
    """``_MAX_PASSES`` bounds the rename **rounds**; the scan needs one check more.

    A set that settles on the last permitted round must be accepted. The bound is
    exercised by shrinking it: an 8-deep chain of ``_Implementation`` names does
    not fit in 128 characters, so the real constant cannot be driven from a model."""

    @staticmethod
    def _impl_chain(depth: int) -> list:
        """``u`` plus `depth` enums, each reserved only once the previous one is renamed.

        ``_CompuMethod`` over an enum is the rule whose derived name can itself be a base.
        """
        names = []
        current = f"u{COMPU_METHOD_SUFFIX}"
        for _ in range(depth):
            names.append(current)
            current = f"{current}{RENAME_SUFFIX}{COMPU_METHOD_SUFFIX}"
        return [enum_data_type("u"), *[enum_data_type(name) for name in names]]

    def test_a_chain_that_settles_on_the_last_permitted_round_is_accepted(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(reconcile, "_MAX_PASSES", 3)

        _registry, reconciled = reconcile_elements(data_types=self._impl_chain(3))

        assert reserved_data_type_names({dt.name: dt for dt in reconciled.data_types}) == {}

    def test_a_chain_one_round_too_deep_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(reconcile, "_MAX_PASSES", 3)

        with pytest.raises(NameCollisionError, match="did not settle"):
            reconcile_elements(data_types=self._impl_chain(4))

    def test_the_swc_half_has_the_same_bound(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(reconcile, "_MAX_PASSES", 1)
        derived = f"A{IMPLEMENTATION_SUFFIX}"
        deeper = f"{derived}{RENAME_SUFFIX}{IMPLEMENTATION_SUFFIX}"

        with pytest.raises(NameCollisionError, match="did not settle"):
            reconcile_elements(swcs=[_imported_swc("A"), _imported_swc(derived), _imported_swc(deeper)])

    def test_the_real_bound_is_eight(self) -> None:
        """Pinned so shrinking it in the source is a deliberate act."""
        assert reconcile._MAX_PASSES == 8


class TestAViolationIsReportedUnderTheNameTheExportDeclared:
    """A violation names the name the export declared, not the renamed one.

    `identifier_violations()` runs **after** both rename phases, so a renamed
    illegal name has already moved when it is checked. The two `*_source_names`
    maps carry the declared name forward — the data-type one is
    `PathRegistry.source_names`, which **both** phases write; they are per
    namespace because a data type and an SWC may legally share one name.
    """

    def test_a_bare_name_collision_rename_is_reported_under_its_source_name(self) -> None:
        """Phase A's half: rule 2 minted `My Type_app` with no reserved-name rename involved."""
        # Both base types, so one layer: rule 2 fires inside one only.
        registry = PathRegistry()
        registry.register("/A/Types/My Type", "My Type", "base_types")
        registry.register("/B/Types/My Type", "My Type", "base_types")

        _registry, reconciled = reconcile_elements(
            data_types=[_primitive("My Type"), _primitive("My Type_app")], registry=registry
        )

        assert reconciled.data_type_source_names == {("base_types", "My Type_app"): "My Type"}
        assert identifier_violations(reconciled, []) == [
            f"data type 'My Type': {REASON_PATTERN}",
            f"data type 'My Type' (renamed to 'My Type_app' by this import): {REASON_PATTERN}",
        ]

    def test_a_renamed_data_type_is_reported_under_its_source_name(self) -> None:
        # The occupant is an application type: a form collides inside its owner's
        # package only.
        derived = f"My Type{COMPU_METHOD_SUFFIX}"
        _registry, reconciled = reconcile_elements(
            data_types=[enum_data_type("My Type"), application_data_type(derived)]
        )

        assert reconciled.data_type_source_names == {("application_types", f"{derived}{RENAME_SUFFIX}"): derived}
        assert identifier_violations(reconciled, []) == [
            f"data type 'My Type': {REASON_PATTERN}",
            f"data type '{derived}' (renamed to '{derived}{RENAME_SUFFIX}' by this import): {REASON_PATTERN}",
        ]

    def test_a_renamed_swc_is_reported_under_its_source_name(self) -> None:
        derived = f"A B{IMPLEMENTATION_SUFFIX}"
        _registry, reconciled = reconcile_elements(swcs=[_imported_swc("A B"), _imported_swc(derived)])

        assert reconciled.swc_source_names == {f"{derived}{RENAME_SUFFIX}": derived}
        assert [line for line in identifier_violations(reconciled, []) if "renamed to" in line] == [
            f"SWC '{derived}' (renamed to '{derived}{RENAME_SUFFIX}' by this import): {REASON_PATTERN}"
        ]

    def test_a_member_of_a_renamed_type_is_reported_under_the_declared_container(self) -> None:
        """The container name is part of the subject, so it maps back too."""
        record = RecordDataType(name=f"Pose{IMPL_SUFFIX}", kind="record", fields=[RecordField(name="x y", type="u16")])
        _registry, reconciled = reconcile_elements(data_types=[_primitive("Pose"), _primitive("u16"), record])

        assert [line for line in identifier_violations(reconciled, []) if "field" in line] == [
            f"record 'Pose{IMPL_SUFFIX}' field 'x y': {REASON_PATTERN}"
        ]

    def test_an_illegal_emitted_name_is_caught_even_when_the_declaration_conforms(self) -> None:
        """A conforming declaration reached under a non-conforming emitted name is still a violation.

        The check does not rest on every minting site being incapable of an illegal
        string (a property broken twice before), and the message leads with the
        string the reader can find in the export.
        """
        emitted = "Foo_app_my _pkg-2"
        reconciled = reconcile.ReconciledModel(
            data_types=[_primitive(emitted)],
            interfaces=[],
            swcs=[],
            connectors=[],
            data_type_source_names={("base_types", emitted): "Foo"},  # keyed `(layer, name)`
        )

        assert identifier_violations(reconciled, []) == [
            f"data type 'Foo' (renamed to '{emitted}' by this import): {REASON_PATTERN}"
        ]

    def test_a_conforming_reconciliation_reports_nothing_and_maps_nothing_back(self) -> None:
        """The normal case: renames happen, and no violation line is produced."""
        derived = f"u16{COMPU_METHOD_SUFFIX}"  # an application type: same package as the enum
        _registry, reconciled = reconcile_elements(data_types=[enum_data_type("u16"), application_data_type(derived)])

        assert reconciled.data_type_source_names == {("application_types", f"{derived}{RENAME_SUFFIX}"): derived}
        assert identifier_violations(reconciled, []) == []


# A connector keeps the export's own ``SHORT-NAME``, which a component rename does
# not touch, so phase B has no connector name to refuse; a duplicate connector name
# is ``map_compositions``' skip (``test_arxml_import_compositions.py``).


class TestTheShorteningPolicy:
    """A candidate over 128 characters keeps its suffix and loses stem."""

    def test_an_over_long_candidate_keeps_the_rename_token_last(self) -> None:
        original = "A" * MAX_IDENTIFIER_LENGTH

        candidate = free_name(original, taken=set())

        assert len(candidate) == MAX_IDENTIFIER_LENGTH
        assert candidate.endswith(RENAME_SUFFIX)
        assert not candidate.endswith(f"{RENAME_SUFFIX}_2"), (
            "the rename token must stay the final one, or the name stops reading as the derived form it is"
        )

    def test_a_truncation_collision_inserts_the_counter_before_the_suffix(self) -> None:
        original = "A" * MAX_IDENTIFIER_LENGTH
        first = free_name(original, taken=set())

        second = free_name(original, taken={first})

        assert second.endswith(f"_2{RENAME_SUFFIX}")
        assert len(second) == MAX_IDENTIFIER_LENGTH, "the stem is re-truncated so the total still fits"
        assert second != first

    def test_the_counter_is_unbounded_and_still_terminates(self) -> None:
        """At 100+ collisions each extra digit costs one more character of stem."""
        original = "A" * MAX_IDENTIFIER_LENGTH
        taken: set[str] = set()

        for _ in range(150):
            candidate = free_name(original, taken)
            assert check_identifier(candidate) is None
            assert candidate not in taken
            taken.add(candidate)

        assert len(taken) == 150

    def test_a_shortened_rename_is_still_reported(self) -> None:
        long_base = "B" * 120
        derived = f"{long_base}{COMPU_METHOD_SUFFIX}"  # an application type: same package as the enum

        registry, reconciled = reconcile_elements(
            data_types=[enum_data_type(long_base), application_data_type(derived)]
        )

        renamed = next(name for name in _names(reconciled) if name != long_base)
        assert len(renamed) == MAX_IDENTIFIER_LENGTH
        assert any(renamed in line for line in registry.renames), (
            "a truncated rename is still a rename and must reach the report"
        )


class TestTheNamesTheImporterMints:
    """The names the importer concatenates itself are owned by the shared length cap.

    They are not reserved-name collisions, so the reconciliation pass does not own them.
    """

    def test_an_external_stub_name_that_has_to_be_disambiguated_still_conforms(self) -> None:
        """An external stub's ``<leaf>_ext<X>`` name, appended through ``fit_identifier``, conforms."""
        segment = "S" * MAX_IDENTIFIER_LENGTH

        name, rank = stub_name(segment, 0, set())

        assert check_identifier(name) is None
        assert (name, rank) == (f"{segment[:123]}_ext0", 0)

    def test_every_name_a_real_import_hands_out_conforms(self, tmp_path: Path) -> None:
        """Both halves of the rule, over everything a real import wrote.

        The ``{bare}_app_{package}`` fallback can fail only the **length** half: an
        ARXML ``SHORT-NAME`` is an ``IDENTIFIER--SIMPLE`` at source.
        """
        model_root, report = import_into_fresh_project(tmp_path, DATA_TYPES_FIXTURE)

        # The ARXML-bound layers only: a requirement id is emitted into needs.json, never
        # as an AUTOSAR SHORT-NAME. The import writes no requirement, so the filter
        # excludes nothing today and states that scope.
        written = [
            Path(path).stem
            for path in report.written_paths
            if Path(path).parent.name != "requirements" and Path(path).parent.parent.name != "requirements"
        ]

        assert written
        for name in written:
            assert check_identifier(name) is None, name


class TestPhaseBNeverProducesADuplicate:
    """The one outcome that must not happen quietly."""

    def test_a_rename_that_creates_a_new_collision_is_resolved_too(self) -> None:
        """A rename that creates a new collision is resolved too: the pass re-scans to a fixed point."""
        first = f"u16{IMPL_SUFFIX}"
        second = f"{first}{RENAME_SUFFIX}{IMPL_SUFFIX}"

        _registry, reconciled = reconcile_elements(
            data_types=[_primitive("u16"), _primitive(first), _primitive(second)],
        )

        assert reserved_data_type_names({dt.name: dt for dt in reconciled.data_types}) == {}
        assert len(_names(reconciled)) == 3, "no rename may collapse two types onto one name"

    def test_a_four_way_bare_name_collision_resolves_rather_than_refusing(self) -> None:
        """Phase A does not run out of names: a fourth declaration gets a fourth distinct name.

        The counter form is the one :func:`free_name` uses, so the two phases mint
        into the shared namespace in one shape.
        """
        # One layer: rule 2 fires only for a collision inside one.
        registry = PathRegistry()
        emitted = [registry.register(f"/{group}/Types/X", "X", "application_types") for group in ("A", "B", "C", "D")]

        assert emitted == ["X", f"X{RENAME_SUFFIX}", f"X{RENAME_SUFFIX}_types", f"X_2{RENAME_SUFFIX}"]
        assert len(set(emitted)) == 4
        for name in emitted:
            assert check_identifier(name) is None

    def test_a_four_way_collision_imports_and_writes_four_distinct_types(self, tmp_path: Path) -> None:
        """The same shape end to end: four files, no refusal, nothing merged.

        *Nothing merged* is a claim about **rule 2** and a CROSS-KIND collision
        alone: two declarations of one name in one kind are merged into one element.
        The identifier refusals' no-output half is
        ``test_arxml_import_names.py::TestEveryNameTheImportMintsConforms::``
        ``test_an_over_length_declared_name_is_refused_not_only_a_pattern_illegal_one``.
        """
        source = tmp_path / "four-way.arxml"
        source.write_text(_four_way_collision_arxml(), encoding="utf-8")
        make_empty_model_root(tmp_path)
        manifest = write_project_manifest(tmp_path)

        report = run_import(str(source), str(manifest))

        # Each layer is its own name space: the implementation `X` keeps the name
        # beside the application `X`, and rule 2 renames only the two further
        # application declarations. Keyed by directory, so the same-name pair is two
        # entries. The counter form is not reachable end to end (one layer holds
        # three application kinds) and is pinned on the registry above.
        written = sorted(
            (Path(path).parent.name, Path(path).stem)
            for path in report.written_paths
            if Path(path).parent.name in {"implementation", "application"}
        )
        written_base = sorted(Path(path).stem for path in report.written_paths if Path(path).parent.name == "base")
        # `Octet` is the base type the implementation type rests on and `Level` the
        # record's and the array's member type -- neither is one of the four contenders.
        assert written == sorted(
            [
                ("implementation", "X"),
                ("application", "X"),
                ("application", f"X{RENAME_SUFFIX}"),
                ("application", f"X{RENAME_SUFFIX}_types"),
                ("application", "Level"),
            ]
        )
        assert written_base == ["Octet"]
        for name in [name for _, name in written] + written_base:
            assert check_identifier(name) is None

    def test_nothing_is_written_under_a_pre_reconciliation_name(self, tmp_path: Path) -> None:
        """The write loop runs after the pass, so no file is written under a name the final model lacks."""
        model_root, report = import_into_fresh_project(tmp_path, DATA_TYPES_FIXTURE)

        # Asserted over every written data type: each file is written under a name
        # the final model declares.
        declared = {dt.name for dt in read_data_types(str(model_root))}
        written = {
            Path(path).stem
            for path in report.written_paths
            if Path(path).parent == model_root / "data_types" / "implementation"
        }
        assert written and written <= declared
        assert (model_element_path(model_root, f"uint16{IMPL_SUFFIX}", kind="value_type")).exists()


# ---------------------------------------------------------------------------
# The writer refuses a name that is not a legal AUTOSAR Identifier
# ---------------------------------------------------------------------------


def _sr_interface(name: str = "ISensor", element_name: str = "value") -> dict:
    return {
        "name": name,
        "kind": "sender_receiver",
        "data_elements": [{"name": element_name, "implementation_type": "float32"}],
    }


class TestTheConnectorGuardThatDidNotExist:
    """Connector names are guarded by ``check_connector_names``.

    ``connector.name`` becomes ``ASSEMBLY-SW-CONNECTOR``'s ``SHORT-NAME``; the guard
    is a sibling of the other three ``check_*_names`` guards rather than part of
    ``check_connectors()``, which is the *compatibility* gate.
    """

    @staticmethod
    def _two_swc_model(tmp_path: Path, connector_name: str) -> Path:
        root = layered_model_root(tmp_path)
        seed_float32(root)
        write_yaml(root / "interfaces" / "i.yaml", _sr_interface())
        seed_swc(
            root, swc_document("Producer", ports=[{"name": "Out", "direction": "provide", "interface": "ISensor"}])
        )
        seed_swc(root, swc_document("Consumer", ports=[{"name": "In", "direction": "require", "interface": "ISensor"}]))
        write_yaml(
            root / "connectors" / "c.yaml",
            {
                "name": connector_name,
                "from": {"swc": "Producer", "port": "Out"},
                "to": {"swc": "Consumer", "port": "In"},
            },
        )
        # A connector is drawn inside a *declared* composition, so a model with
        # connectors needs a root for the writer to place them.
        write_root_composition(root, ["Producer", "Consumer"])
        return root

    def test_a_hand_edited_connector_name_is_refused(self, tmp_path: Path) -> None:
        """A consistent connector with an invalid ``SHORT-NAME`` is refused for the name."""
        root = self._two_swc_model(tmp_path, "My Connector")

        message = refused(root, tmp_path / "out.arxml")

        assert "'My Connector'" in message
        assert REASON_PATTERN in message
        assert "connectors/" in message

    def test_the_same_model_generates_with_a_conforming_connector_name(self, tmp_path: Path) -> None:
        """The control: nothing but the name is wrong with that model."""
        root = self._two_swc_model(tmp_path, "MyConnector")

        text = Path(generate_arxml(str(root), str(tmp_path / "out.arxml"))).read_text(encoding="utf-8")

        assert "<SHORT-NAME>MyConnector</SHORT-NAME>" in text

    def test_it_runs_before_the_compatibility_check(self, tmp_path: Path) -> None:
        """The guard runs before the compatibility check and before anything is emitted.

        A connector both badly named and inconsistent is refused for the name.
        """
        root = self._two_swc_model(tmp_path, "My Connector")
        write_yaml(
            root / "connectors" / "c.yaml",
            {
                "name": "My Connector",
                "from": {"swc": "Producer", "port": "Out"},
                "to": {"swc": "Nonexistent", "port": "In"},
            },
        )

        message = refused(root, tmp_path / "out.arxml")

        assert "'My Connector'" in message
        assert "Connector consistency check failed" not in message

    def test_a_connector_less_model_is_still_not_connector_checked(self, tmp_path: Path) -> None:
        """A model with neither connectors nor compositions generates; the guard is a no-op on an empty list.

        The emptiness is measured on the tag: the writer invents no composition, so
        the document carries no ``COMPOSITION-SW-COMPONENT-TYPE`` element.
        """
        root = layered_model_root(tmp_path)
        seed_float32(root)
        write_yaml(root / "interfaces" / "i.yaml", _sr_interface())
        seed_swc(
            root, swc_document("Producer", ports=[{"name": "Out", "direction": "provide", "interface": "ISensor"}])
        )

        text = Path(generate_arxml(str(root), str(tmp_path / "out.arxml"))).read_text(encoding="utf-8")

        assert COMPOSITION_SWC_TAG not in text
        assert check_connector_names([]) is None


class TestEveryGuardRefusesADeclaredName:
    """One case per domain, including the members no ``check_*_names`` sees."""

    def test_a_data_type_name(self, tmp_path: Path) -> None:
        root = layered_model_root(tmp_path)
        write_yaml(model_element_path(root, "t", kind="base_type"), {**FLOAT32, "name": "my type"})

        message = refused(root, tmp_path / "out.arxml")

        assert "'my type'" in message
        assert "data_types/" in message

    def test_an_interface_name(self, tmp_path: Path) -> None:
        root = layered_model_root(tmp_path)
        seed_float32(root)
        write_yaml(root / "interfaces" / "i.yaml", _sr_interface(name="I-Sensor"))

        assert "'I-Sensor'" in refused(root, tmp_path / "out.arxml")

    def test_a_data_element_name(self, tmp_path: Path) -> None:
        root = layered_model_root(tmp_path)
        seed_float32(root)
        write_yaml(root / "interfaces" / "i.yaml", _sr_interface(element_name="my value"))

        message = refused(root, tmp_path / "out.arxml")

        assert "'my value'" in message
        assert "Interface 'ISensor' data element name" in message

    def test_an_operation_name(self, tmp_path: Path) -> None:
        root = layered_model_root(tmp_path)
        write_yaml(
            root / "interfaces" / "i.yaml",
            {"name": "ICtl", "kind": "client_server", "operations": [{"name": "do it", "arguments": []}]},
        )

        assert "'do it'" in refused(root, tmp_path / "out.arxml")

    def test_an_operation_argument_name(self, tmp_path: Path) -> None:
        """A legal interface name with an illegal argument is still refused.

        The argument is the deepest nested ``SHORT-NAME`` the interface guard owns."""
        root = layered_model_root(tmp_path)
        seed_float32(root)
        write_yaml(
            root / "interfaces" / "i.yaml",
            {
                "name": "ICtl",
                "kind": "client_server",
                "operations": [
                    {
                        "name": "Do",
                        "arguments": [{"name": "in.value", "direction": "in", "implementation_type": "float32"}],
                    }
                ],
            },
        )

        message = refused(root, tmp_path / "out.arxml")

        assert "'in.value'" in message
        assert "operation 'Do' argument name" in message

    def test_a_swc_name(self, tmp_path: Path) -> None:
        root = layered_model_root(tmp_path)
        seed_swc(root, swc_document(BAD_NAME))

        message = refused(root, tmp_path / "out.arxml")

        assert f"'{BAD_NAME}'" in message
        assert "swc/" in message

    def test_a_port_name(self, tmp_path: Path) -> None:
        root = layered_model_root(tmp_path)
        seed_float32(root)
        write_yaml(root / "interfaces" / "i.yaml", _sr_interface())
        seed_swc(root, swc_document("A", ports=[{"name": "my port", "direction": "provide", "interface": "ISensor"}]))

        assert "'my port'" in refused(root, tmp_path / "out.arxml")

    def test_a_runnable_name(self, tmp_path: Path) -> None:
        root = layered_model_root(tmp_path)
        seed_swc(root, swc_document("A", runnables=[{"name": "9run"}]))

        assert "'9run'" in refused(root, tmp_path / "out.arxml")

    def test_an_enum_literal_name(self, tmp_path: Path) -> None:
        """Enum literals are checked at emit time by ``_check_enum_literals``, not ``check_data_type_names``."""
        root = layered_model_root(tmp_path)
        write_yaml(
            model_element_path(root, "e", kind="enum"),
            {"name": "Gear_T", "kind": "enum", "literals": [{"name": "1st", "value": 0}]},
        )

        message = refused(root, tmp_path / "out.arxml")

        assert "'1st'" in message
        assert "Gear_T" in message

    def test_a_record_field_name(self, tmp_path: Path) -> None:
        """The record twin, validated by ``_check_record_fields``."""
        root = layered_model_root(tmp_path)
        seed_float32(root)
        write_yaml(
            model_element_path(root, "r", kind="record"),
            {"name": "Pose_T", "kind": "record", "fields": [{"name": "x pos", "type": "float32"}]},
        )

        message = refused(root, tmp_path / "out.arxml")

        assert "'x pos'" in message
        assert "Pose_T" in message


class TestEveryGeneratedFormIsRefusedToo:
    """The declared name does not predict the emitted one: twelve forms lengthen it.

    ``_InternalBehavior`` (17 characters) and the two event prefixes are the ones no
    declared-name check can catch. Eight are single-name forms; the four joint ones
    have classes of their own (:class:`TestTheFourGuardsAgreeAboutTheInitConstant`,
    :class:`TestTheFourGuardsAgreeAboutTheAccessPoints`). ``{x}_Unit``, ``{x}_Compu``
    and ``{x}_Range`` are reserved per *declared field*; their reporting half is also
    pinned in ``test_validator_identifier.py``. A base type and a value type are
    charged for **nothing**: their former forms are retired.
    """

    def test_a_base_type_has_no_generated_form_to_refuse(self, tmp_path: Path) -> None:
        """A base type generates no form: a name that would have overflowed one generates cleanly."""
        name = "P" * (MAX_IDENTIFIER_LENGTH - len(IMPL_SUFFIX) + 1)
        root = layered_model_root(tmp_path)
        write_yaml(model_element_path(root, "t", kind="base_type"), {**FLOAT32, "name": name})
        assert check_identifier(name) is None

        text = Path(generate_arxml(str(root), str(tmp_path / "out.arxml"))).read_text(encoding="utf-8")

        assert f"<SHORT-NAME>{name}</SHORT-NAME>" in text
        assert f"{name}{IMPL_SUFFIX}" not in text
        assert f"{name}{APP_VIEW_SUFFIX}" not in text

    def test_a_value_type_has_no_generated_form_to_refuse(self, tmp_path: Path) -> None:
        """A value type at the **full** 128 characters generates: it is charged for no retired ``_AppView``."""
        name = "V" * MAX_IDENTIFIER_LENGTH
        root = layered_model_root(tmp_path)
        write_yaml(model_element_path(root, "b", kind="base_type"), FLOAT32)
        write_yaml(
            model_element_path(root, "t", kind="value_type"), {"name": name, "kind": "value_type", "base": "float32"}
        )
        assert check_identifier(name) is None

        text = Path(generate_arxml(str(root), str(tmp_path / "out.arxml"))).read_text(encoding="utf-8")

        assert f"<SHORT-NAME>{name}</SHORT-NAME>" in text
        assert f"{name}{APP_VIEW_SUFFIX}" not in text

    def test_an_application_types_declared_forms_are_refused(self, tmp_path: Path) -> None:
        """The three field-scoped forms, through the editing engine.

        The scope is the *declared field*, not the kind: declaring each of the three is charged for its form at
        a length that overflows it, and the same name declaring **none** is committed.
        """
        project = tmp_path
        commit_on_scaffold(project / "model")
        declared: dict[str, dict[str, object]] = {
            UNIT_SUFFIX: {"unit": "km/h"},
            COMPU_SUFFIX: {"conversion": {"factor": 1.0, "offset": 0.0}},
            RANGE_SUFFIX: {"range": {"min": 0.0, "max": 1.0}},
        }
        for suffix, fields in declared.items():
            name = "A" * (MAX_IDENTIFIER_LENGTH - len(suffix) + 1)
            assert check_identifier(name) is None, "the DECLARED name is legal; only the derived one is not"

            response = engine_refused(
                project, create("application_types", name, {"name": name, "kind": "application_type", **fields})
            )

            assert response["error"] == "invalid-identifier"
            assert response["addresses"] == [{"layer": "application_types", "element": name}]
            assert f"{name}{suffix}" in response["message"]

        # The inversion: declaring NONE of the fields generates no form, so the
        # name is ordinary. A guard scoped to the kind would refuse this.
        longest = "A" * (MAX_IDENTIFIER_LENGTH - len(UNIT_SUFFIX) + 1)
        commit(project, create("application_types", longest, {"name": longest, "kind": "application_type"}))

        assert [data_type.name for data_type in read_layer(str(project / "model"), "application_types")] == [longest]

    def test_the_compu_method_form_of_an_enum(self, tmp_path: Path) -> None:
        name = "E" * (MAX_IDENTIFIER_LENGTH - len(COMPU_METHOD_SUFFIX) + 1)
        root = layered_model_root(tmp_path)
        write_yaml(
            model_element_path(root, "t", kind="enum"),
            {"name": name, "kind": "enum", "literals": [{"name": "A", "value": 0}]},
        )

        message = refused(root, tmp_path / "out.arxml")

        assert f"{name}{COMPU_METHOD_SUFFIX}" in message
        assert f"{name}{UNIT_SUFFIX}" not in message, "an enum declares no unit — see the field scope"

    def test_the_implementation_form_of_a_component(self, tmp_path: Path) -> None:
        name = "S" * (MAX_IDENTIFIER_LENGTH - len(IMPLEMENTATION_SUFFIX) + 1)
        root = layered_model_root(tmp_path)
        seed_swc(root, swc_document(name))

        assert f"{name}{IMPLEMENTATION_SUFFIX}" in refused(root, tmp_path / "out.arxml")

    def test_a_112_character_component_is_refused_for_its_internal_behavior(self, tmp_path: Path) -> None:
        """At 112 characters ``_Implementation`` is legal and ``_InternalBehavior`` is not."""
        name = "S" * 112
        assert check_identifier(f"{name}{IMPLEMENTATION_SUFFIX}") is None
        root = layered_model_root(tmp_path)
        seed_swc(root, swc_document(name))

        message = refused(root, tmp_path / "out.arxml")

        assert f"{name}{INTERNAL_BEHAVIOR_SUFFIX}" in message
        assert f"{name}{IMPLEMENTATION_SUFFIX}'" not in message

    def test_the_timing_event_form(self, tmp_path: Path) -> None:
        runnable = "R" * (MAX_IDENTIFIER_LENGTH - len(TIMING_EVENT_PREFIX) + 1)
        root = layered_model_root(tmp_path)
        seed_swc(
            root, swc_document("A", runnables=[{"name": runnable, "events": [{"type": "timing", "period": 0.01}]}])
        )

        assert f"{TIMING_EVENT_PREFIX}{runnable}" in refused(root, tmp_path / "out.arxml")

    def test_the_init_event_form(self, tmp_path: Path) -> None:
        runnable = "R" * (MAX_IDENTIFIER_LENGTH - len(INIT_EVENT_PREFIX) + 1)
        root = layered_model_root(tmp_path)
        seed_swc(root, swc_document("A", runnables=[{"name": runnable, "events": [{"type": "init"}]}]))

        assert f"{INIT_EVENT_PREFIX}{runnable}" in refused(root, tmp_path / "out.arxml")

    def test_an_event_name_that_only_overflows_after_the_retroactive_counter(self, tmp_path: Path) -> None:
        """The check runs on the name the writer actually emits.

        ``_unique_event_names`` renames the **first** event retroactively, so a legal
        127-character ``TMT_`` name becomes 129 characters once a second event lands
        on the runnable; the guard reads the final list.
        """
        runnable = "R" * (MAX_IDENTIFIER_LENGTH - len(TIMING_EVENT_PREFIX) - 1)
        assert check_identifier(f"{TIMING_EVENT_PREFIX}{runnable}") is None
        root = layered_model_root(tmp_path)
        seed_swc(
            root,
            swc_document(
                "A",
                runnables=[
                    {
                        "name": runnable,
                        "events": [{"type": "timing", "period": 0.01}, {"type": "timing", "period": 0.02}],
                    }
                ],
            ),
        )

        message = refused(root, tmp_path / "out.arxml")

        assert f"{TIMING_EVENT_PREFIX}{runnable}_0" in message
        assert f"{TIMING_EVENT_PREFIX}{runnable}_1" in message

    def test_the_same_runnable_with_one_event_still_generates(self, tmp_path: Path) -> None:
        """The control for the case above: no counter, no overflow, no refusal."""
        runnable = "R" * (MAX_IDENTIFIER_LENGTH - len(TIMING_EVENT_PREFIX) - 1)
        root = layered_model_root(tmp_path)
        seed_swc(
            root, swc_document("A", runnables=[{"name": runnable, "events": [{"type": "timing", "period": 0.01}]}])
        )

        assert Path(generate_arxml(str(root), str(tmp_path / "out.arxml"))).exists()

    def test_an_event_form_is_not_refused_when_the_runnable_name_already_is(self, tmp_path: Path) -> None:
        """One root cause, one offender: a bad runnable name is not reported again as its event.

        The name fails the **pattern** half, since ``TMT_9run`` is itself legal.
        """
        root = layered_model_root(tmp_path)
        seed_swc(
            root, swc_document("A", runnables=[{"name": "my run", "events": [{"type": "timing", "period": 0.01}]}])
        )
        assert check_identifier(f"{TIMING_EVENT_PREFIX}my run") == REASON_PATTERN

        message = refused(root, tmp_path / "out.arxml")

        assert "'my run'" in message
        assert TIMING_EVENT_PREFIX not in message, "the emitted event name is the same root cause, reported once"


class TestTheWriterAndTheValidatorAgree:
    """Every refusal ``generate_arxml`` can raise is also a validator check.

    Agreement is on the offending **name** and the shared **reason** constant, not
    on the sentence: the writer batches a guard's offenders into one ``ValueError``
    while the validator emits one issue each."""

    @staticmethod
    def _both(root: Path, tmp_path: Path) -> tuple[str, list[str]]:
        message = refused(root, tmp_path / "out.arxml")
        return message, check_identifier_conformance(str(root)).issues

    def test_a_declared_name_fails_both_with_the_same_reason(self, tmp_path: Path) -> None:
        root = layered_model_root(tmp_path)
        seed_swc(root, swc_document(BAD_NAME))

        message, issues = self._both(root, tmp_path)

        assert len(issues) == 1, issues
        assert f"'{BAD_NAME}'" in message and f"'{BAD_NAME}'" in issues[0]
        assert REASON_PATTERN in message and REASON_PATTERN in issues[0]

    def test_a_generated_form_fails_both_with_the_same_reason(self, tmp_path: Path) -> None:
        name = "S" * 112
        root = layered_model_root(tmp_path)
        seed_swc(root, swc_document(name))

        message, issues = self._both(root, tmp_path)

        assert len(issues) == 1, issues
        emitted = f"{name}{INTERNAL_BEHAVIOR_SUFFIX}"
        assert emitted in message and emitted in issues[0]
        assert REASON_LENGTH in message and REASON_LENGTH in issues[0]

    def test_the_writer_batches_where_the_validator_lists(self, tmp_path: Path) -> None:
        """Two offenders in one guard's domain are one ``ValueError`` and two issues.

        The deliberate difference in shape, pinned so nobody 'fixes' it into message equality."""
        root = layered_model_root(tmp_path)
        seed_swc(root, swc_document("A", ports=[{"name": "p 1", "direction": "provide", "interface": "I"}]))
        seed_swc(root, swc_document("B", runnables=[{"name": "r 2"}]))

        message, issues = self._both(root, tmp_path)

        assert "'p 1'" in message and "'r 2'" in message
        assert len(issues) == 2, issues


class TestAConformingModelIsUnaffected:
    """No name in the goldens' models violates the rule, so their output does not move.

    A moved golden is a finding to report, not a golden to regenerate
    (``fixtures/arxml_golden/README.md``)."""

    @pytest.mark.parametrize("name", sorted(GOLDEN_MODEL_ROOTS))
    def test_the_populated_goldens_are_byte_identical(self, name: str, tmp_path: Path) -> None:
        output = generate_arxml(str(GOLDEN_MODEL_ROOTS[name]), str(tmp_path / f"{name}.arxml"))

        assert Path(output).read_text(encoding="utf-8") == read_golden(name)

    def test_the_empty_golden_is_byte_identical(self, tmp_path: Path) -> None:
        """The degenerate model every guard sees as an empty list, the connector guard included."""
        output = generate_arxml(str(make_empty_model_root(tmp_path)), str(tmp_path / "empty.arxml"))

        assert Path(output).read_text(encoding="utf-8") == read_golden("empty-4.2.2")
