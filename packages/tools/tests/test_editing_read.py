"""``read``: the addressed content, and what a vector exchange cannot state about itself.

The three shipped read vectors are the acceptance floor (``test_editing_vectors.py``). Here:

* **a read is not a write channel and discloses no storage**: on the seeded project no layer answer, in any form,
  holds a :data:`STORAGE_MARKERS` entry or the project's location, nor a miss's detail a marker (another model's
  authored value, such as a stub's ``external_ref``, may hold a separator); a read writes no byte and no audit record;
* **vocabulary fidelity as a rule**: every element of every layer is answered in exactly the field
  set the registry publishes for its kind, aliases resolved;
* **the ordering rule**, including the case that separates it from the readers' identity sort and
  the case that shows a file name takes no part in it;
* **the typed miss**, at each of the five places an address can fail;
* **the form**: the default table over the four address shapes, an explicit override of each, the
  echoed form (the one served, not the one asked for), and ``full`` matching the recorded per-layer
  digests, re-recorded for a model change and never for a width change.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import editing_vector_fixtures as fixtures
import pytest
import scale_model
from editing_read_support import (
    BASIC_MODEL_ROOT,
    FORMS,
    member_slice_read,
    project,  # noqa: F401 - the fixture, found by name
    vector_project,
)
from model_files import make_empty_model_root, model_element_path, write_model_element
from pydantic import BaseModel
from swcraft_tools.editing import registry as reg
from swcraft_tools.editing.address import (
    Address,
    AddressError,
    FieldStep,
    KeyStep,
    MemberStep,
    attribute_for,
    member_identity_of,
    member_matches,
    resolve,
)
from swcraft_tools.editing.discovery import discover
from swcraft_tools.editing.engine import HostChannel, handle_request
from swcraft_tools.editing.protocol import (
    EnvelopeError,
    ReadRequest,
    WhereClause,
)
from swcraft_tools.editing.read import (
    HINT_PAGE_SIZE,
    RESPONSE_BUDGET_WIRE_BYTES,
    OverBudget,
    ReadClauses,
    ReadMissError,
    UnknownFilterField,
    default_form,
    filter_kinds,
    measure,
    measure_response,
    read,
    read_answer,
    read_value,
)
from swcraft_tools.model_registry import use_registry
from swcraft_tools.snapshot import load_snapshot
from synthetic_support import merged_registry

#: Substrings that would mean a response disclosed where an element is stored: either separator,
#: the file suffix every layer stores, and the two manifest root keys a passport-shaped leak carries.
STORAGE_MARKERS = ("/", "\\", ".yaml", "model_root", "dist_root")


#: Per layer, the SHA-256 of ``json.dumps(read_value(snapshot, Address(layer=L)), ensure_ascii=False)``
#: over ``examples/basic``. The oracle that no width mechanism moves the full form. A change to the
#: MODEL (a declared field published at its default) moves a row: the
#: row is re-recorded, after checking the old digest returns with the new keys removed, and the
#: assertion is never widened.
BASIC_FULL_LAYER_DIGESTS: dict[str, str] = {
    # The five layers whose kinds declare `uuid` re-recorded for the values `examples/basic` states; with each
    # `uuid` set back to `null` they return their digests from before the example held any.
    "swc": "df7c0c2e223b8da65942073eb77f85f781beaa89359bddbd6b79618fc468756f",
    "interfaces": "96db35d1bcaf1ceec71a4c543aa5dbbba7d1bc573d8257b11a5c4d8e18627b1a",
    "connectors": "4f1cf2c4a0fc9be0859577d44d84f72c90eb0d3b483fa4c831b7d3326dbed117",
    # The `base_types` answer followed by the `implementation_types` one (`LAYERS_THIS_ROW_SPANS`).
    "implementation_types": "d5ca8d27cb68b0ab7cb2c98a344b9dc1a9a9fb2699e0a0347a2f42964fc351a0",
    # With `delivered` and `import_source` removed, the requirements row returns its digest from before they existed.
    "requirements": "94eb6ac589e683ed21e4f3c11ad6f6a3503c456ae9762e335fc602614784b17a",
    "compositions": "b2913ffd87d0598ef8b34845eb19bd7e7f164fb767344a43cd0ae7a33eab7938",
    "tasks": "b746df516b01f9d10dcff7371711a5e050959a69b802640adc62f0bbb4a76d77",
    "sequences": "101e686884082f5c022ca44996cf9d743215bbed9817d56d64b5182bcdcd0515",
    "hardware": "6911b07afe06a26dd920b6ec0e0b02a678e34d5522c48f8359edd97b4ddece3f",
}


#: The reference type :func:`_seed_a_later_kind` adds: its identity sorts FIRST in the readers'
#: ordinal order (``A`` < ``V`` < ``f``) and its kind ranks LAST, the disagreement ordering tests need.
LATER_KIND = "AaaRef"


def _seed_a_later_kind(project: Any) -> None:  # noqa: F811 - the imported fixture
    """Give the seeded ``implementation_types`` layer a second kind, ranked after the two value types.

    The ``read-data-types-layer`` vector's layer is one kind, on which the kind rank is a no-op; a
    reference type over one of the value types restores the case.
    """
    write_model_element(
        Path(project.resolved_model_root),
        {"name": LATER_KIND, "kind": "reference_type", "base": "float32"},
    )


@pytest.fixture
def snapshot(project: Any) -> Any:  # noqa: F811 - the imported fixture
    return load_snapshot(str(project.resolved_model_root))


def _strings(value: Any) -> list[str]:
    """Every string in a response, keys and values, at every depth.

    Walked rather than ``json.dumps``-ed: the serializer escapes non-ASCII as ``\\uXXXX``, a backslash
    the response does not contain.
    """
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [key for key in value] + [item for value_ in value.values() for item in _strings(value_)]
    if isinstance(value, list):
        return [item for value_ in value for item in _strings(value_)]
    return []


def _tree_digest(root: Path) -> str:
    """Every file under *root*, by relative path and content."""
    digest = hashlib.sha256()
    for path in sorted((p for p in root.rglob("*") if p.is_file()), key=lambda path: path.as_posix()):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


# The response envelope


def test_the_response_carries_exactly_the_four_declared_keys(project: Any) -> None:  # noqa: F811 - the imported fixture
    response = read(project, Address(layer="swc", element="ExampleSWC"))
    assert set(response) == {"response", "address", "form", "value"}
    assert response["response"] == "read"


def test_a_read_carries_no_baseline_token_and_no_audit_ref(project: Any) -> None:  # noqa: F811 - the imported fixture
    # A read proposes nothing: no token to make conditional, no lifecycle record to point at.
    response = read(project, Address(layer="implementation_types"))
    assert "baseline" not in response
    assert "audit_ref" not in response


def test_the_address_is_echoed_exactly_as_sent(project: Any) -> None:  # noqa: F811 - the imported fixture
    sent = {
        "layer": "swc",
        "element": "ExampleSWC",
        "path": [{"field": "ports"}, {"member": "pOut"}, {"field": "interface"}],
    }
    assert read(project, Address.from_json(sent))["address"] == sent


# Granularity: layer, element, field, member, map entry


def test_a_layer_address_answers_every_element(snapshot: Any) -> None:
    value = read_value(snapshot, Address(layer="hardware"))
    # The hardware kinds share one identity namespace and directory, answered in the snapshot's order.
    assert [element["name"] for element in value] == ["CPU", "CORE0", "RAM0", "PARTITION0"]


def test_an_element_address_answers_the_whole_element(snapshot: Any) -> None:
    value = read_value(snapshot, Address(layer="swc", element="ExampleSWC"))
    assert value["name"] == "ExampleSWC"
    assert value["memory"] == {"RAM0": 2048}


def test_a_field_address_answers_the_field(snapshot: Any) -> None:
    address = Address(layer="tasks", element="Task_10ms", path=(FieldStep("wcet"),))
    assert read_value(snapshot, address) == "1200us"


def test_a_member_address_answers_the_member(snapshot: Any) -> None:
    address = Address(layer="swc", element="ExampleSWC", path=(FieldStep("ports"), MemberStep("pOut")))
    assert read_value(snapshot, address) == {
        "name": "pOut",
        "direction": "provide",
        "interface": "IExample",
        "observed_interface": None,
        "description": "Example output port providing data",
        "measures": {},
        "com_specs": [],
        "satisfies": [],
        "uuid": "27fbd23e-083e-4b83-8e7d-1d2f0cbb9c36",
    }


def test_a_map_entry_address_answers_the_entry(snapshot: Any) -> None:
    address = Address(layer="swc", element="ExampleSWC", path=(FieldStep("memory"), KeyStep("RAM0")))
    assert read_value(snapshot, address) == 2048


def test_a_whole_value_member_answers_itself(snapshot: Any) -> None:
    # `Runnable.events` is a `whole_value` list: the member IS its identity, less every field at its
    # contract default, while the value answered is the full one.
    event = {"type": "timing", "period": 0.01}
    address = Address(
        layer="swc",
        element="ExampleSWC",
        path=(FieldStep("runnables"), MemberStep("ExampleRun"), FieldStep("events"), MemberStep(event)),
    )
    held = "783213aa-11d0-4643-a3e7-f16c8f983545"
    assert read_value(snapshot, address) == {**event, "disabled_modes": [], "name": None, "uuid": held}


# The vocabulary: exactly what discovery declared, aliases already resolved


def _declared_kind(layer: Any, published: dict[str, Any]) -> Any:
    """The element kind a published element is, read off its discriminator."""
    kinds = layer.top_level_kinds
    if len(kinds) == 1:
        return kinds[0]
    discriminator = kinds[0].discriminator_field
    return next(kind for kind in kinds if published.get(discriminator) == kind.kind)


@pytest.mark.parametrize("layer_name", reg.REGISTRY.layer_names)
def test_every_element_is_answered_in_the_registrys_field_vocabulary(snapshot: Any, layer_name: str) -> None:
    layer = reg.REGISTRY.layer(layer_name)
    # `full` by name: a layer address defaults to `summary`.
    published_elements = read_value(snapshot, Address(layer=layer_name), form="full")
    assert len(published_elements) == len(getattr(snapshot, layer.snapshot_attribute))
    for published in published_elements:
        kind = _declared_kind(layer, published)
        # `all_fields`, not `schema_fields`: a read publishes the placement field too.
        assert tuple(published) == reg.REGISTRY.all_fields(kind.kind)


def test_an_aliased_field_is_answered_under_its_published_name(snapshot: Any) -> None:
    # `Connector.from_` is the one aliased field: addressed, answered and reported as `from`.
    value = read_value(snapshot, Address(layer="connectors", element="Example_to_Consumer"))
    assert "from_" not in value
    # An endpoint names a type, and the unset `composition` is answered as `null`: the file carries
    # one key and the answer carries both (the read side of the exactly-one rule).
    assert value["from"] == {"swc": "ExampleSWC", "composition": None, "port": "pOut"}


def test_a_nested_member_is_answered_in_its_own_kinds_vocabulary(snapshot: Any) -> None:
    address = Address(layer="swc", element="ExampleSWC", path=(FieldStep("runnables"), MemberStep("ExampleRun")))
    assert tuple(read_value(snapshot, address)) == reg.REGISTRY.all_fields("runnable")


# `group`: a declared field answered from placement metadata


def test_group_is_answered_as_a_declared_field(snapshot: Any) -> None:
    value = read_value(snapshot, Address(layer="swc", element="ExampleSWC"))
    assert value["group"] == "example"
    assert list(value)[: len(reg.REGISTRY.all_fields("swc"))] == list(reg.REGISTRY.all_fields("swc"))


def test_group_is_addressable_on_its_own(snapshot: Any) -> None:
    address = Address(layer="swc", element="ExampleSWC", path=(FieldStep("group"),))
    assert read_value(snapshot, address) == "example"


def test_group_reports_the_directory_the_element_actually_sits_in(tmp_path: Path) -> None:
    # Read from placement metadata: moving the file moves the answer; `SWComponent` has no `group`.
    project = vector_project(tmp_path)  # noqa: F811 - shadows the imported fixture
    model_root = Path(project.resolved_model_root)
    moved = model_root / "swc" / "sensors"
    moved.mkdir()
    (model_root / "swc" / "example" / "ExampleSWC.yaml").rename(moved / "ExampleSWC.yaml")

    value = read_value(load_snapshot(str(model_root)), Address(layer="swc", element="ExampleSWC"))
    assert value["group"] == "sensors"


def test_a_layer_read_answers_group_for_every_component(snapshot: Any) -> None:
    assert {element["group"] for element in read_value(snapshot, Address(layer="swc"))} == {"example"}


def test_a_long_but_legal_group_directory_is_still_readable(tmp_path: Path) -> None:
    """A guard on stored data refuses only what the filesystem could not hold.

    The identity bound's 65-byte file-name overhead (``.yaml`` plus the staging suffix) is one a directory never
    carries; a directory inside the component limit and outside the identity bound is read, never a refused layer read.
    """
    project = vector_project(tmp_path)  # noqa: F811 - shadows the imported fixture
    model_root = Path(project.resolved_model_root)
    group = "g" * 200
    assert len(group.encode("utf-8")) <= 255
    moved = model_root / "swc" / group
    moved.mkdir()
    (model_root / "swc" / "example" / "ExampleSWC.yaml").rename(moved / "ExampleSWC.yaml")
    snapshot = load_snapshot(str(model_root))

    # Both read shapes: the whole-layer read is refused entirely by one such file.
    assert read_value(snapshot, Address(layer="swc", element="ExampleSWC"))["group"] == group
    assert group in {element["group"] for element in read_value(snapshot, Address(layer="swc"))}


# Ordering: deterministic and registry-owned


def test_a_layer_answer_is_ordered_by_declared_kind_then_by_the_readers_order(tmp_path: Path) -> None:
    # The loader sorts a layer by identity, ordinally (`AaaRef` < `VehicleSpeed_kph` < `float32`);
    # ranking by declared kind answers the two value types first and the reference type after them.
    project = vector_project(tmp_path, "read-data-types-layer")  # noqa: F811 - shadows the imported fixture
    _seed_a_later_kind(project)
    value = read(project, Address(layer="implementation_types"), form="full")["value"]
    assert [(element["name"], element["kind"]) for element in value] == [
        ("VehicleSpeed_kph", "value_type"),
        ("float32", "value_type"),
        (LATER_KIND, "reference_type"),
    ]


def test_the_same_model_answers_the_same_order_every_time(snapshot: Any) -> None:
    answers = [read_value(snapshot, Address(layer="implementation_types")) for _ in range(3)]
    assert answers[0] == answers[1] == answers[2]


def test_a_file_name_takes_no_part_in_any_forms_order_or_its_pages(tmp_path: Path) -> None:
    """The reader's order inside a kind is identity, whatever the files are called.

    The two value types' files are renamed into the reverse of their identity order; every form and a
    one-element page walk still answer ``VehicleSpeed_kph`` before ``float32``.
    """
    project = vector_project(tmp_path, "read-data-types-layer")  # noqa: F811 - shadows the imported fixture
    _seed_a_later_kind(project)
    directory = Path(project.resolved_model_root) / "data_types" / "implementation"
    (directory / "float32.yaml").rename(directory / "aa.yaml")
    (directory / "VehicleSpeed_kph.yaml").rename(directory / "zz.yaml")
    expected = ["VehicleSpeed_kph", "float32", LATER_KIND]

    for form in ("summary", "full"):
        assert [
            element["name"] for element in read(project, Address(layer="implementation_types"), form=form)["value"]
        ] == (expected), form
    assert read(project, Address(layer="implementation_types"), form="index")["value"]["identities"] == expected

    walked: list[Any] = []
    request: dict[str, Any] = {"form": "index", "limit": 1}
    while True:
        answer = _paged(project, {"layer": "implementation_types"}, **request)
        walked.extend(answer["value"]["identities"])
        if "next" not in answer["page"]:
            break
        request = {"form": "index", "limit": 1, "after": answer["page"]["next"]}
    assert walked == expected


def test_a_single_kind_layer_keeps_the_readers_own_order(snapshot: Any) -> None:
    # A layer with one top-level kind is answered exactly as the reader produced it.
    assert [element["name"] for element in read_value(snapshot, Address(layer="swc"))] == [
        component.name for component in snapshot.swcs
    ]


# The typed miss


@pytest.mark.parametrize(
    ("address", "reason"),
    [
        (Address(layer="no_such_layer"), "no_such_layer"),
        (Address(layer="swc", element="NoSuchSWC"), "no_such_element"),
        (Address(layer="swc", element="ExampleSWC", path=(FieldStep("safety_level"),)), "no_such_field"),
        (
            Address(layer="swc", element="ExampleSWC", path=(FieldStep("ports"), MemberStep("pNope"))),
            "no_such_member",
        ),
        (
            Address(layer="swc", element="ExampleSWC", path=(FieldStep("memory"), KeyStep("ROM"))),
            "no_such_key",
        ),
    ],
    ids=["layer", "element", "field", "member", "key"],
)
def test_an_address_that_resolves_against_nothing_is_a_typed_miss(snapshot: Any, address: Address, reason: str) -> None:
    with pytest.raises(ReadMissError) as raised:
        read_value(snapshot, address)
    assert raised.value.miss.reason == reason
    assert raised.value.miss.address == address


def test_the_miss_names_the_step_that_failed(snapshot: Any) -> None:
    address = Address(layer="swc", element="ExampleSWC", path=(FieldStep("ports"), MemberStep("pNope")))
    with pytest.raises(ReadMissError) as raised:
        read_value(snapshot, address)
    assert raised.value.miss.step_index == 1
    assert raised.value.miss.step == MemberStep("pNope")


def test_a_miss_discloses_no_storage(snapshot: Any) -> None:
    with pytest.raises(ReadMissError) as raised:
        read_value(snapshot, Address(layer="swc", element="NoSuchSWC"))
    assert not any(marker in raised.value.miss.detail for marker in STORAGE_MARKERS)


# A read discloses no storage and changes nothing


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("layer_name", reg.REGISTRY.layer_names)
def test_no_layer_answer_discloses_a_path_extension_or_separator(project: Any, layer_name: str, form: str) -> None:  # noqa: F811 - the imported fixture
    # Every form: `group` is in the summary and the full answer, and `index` publishes identities.
    answer = read(project, Address(layer=layer_name), form=form)
    offenders = [text for text in _strings(answer) if any(m in text for m in STORAGE_MARKERS)]
    assert not offenders, f"{layer_name} answered {form} with {offenders} in it"


def test_no_answer_contains_the_projects_own_location(project: Any) -> None:  # noqa: F811 - the imported fixture
    # The fixture root is a tmp path no model string can hold, so any component of it is a leak.
    root = Path(project.resolved_model_root)
    serialized = json.dumps(
        [read(project, Address(layer=name), form=form) for name in reg.REGISTRY.layer_names for form in FORMS]
    )
    assert str(root) not in serialized
    assert root.name not in serialized


def test_a_read_leaves_the_project_byte_identical(project: Any) -> None:  # noqa: F811 - the imported fixture
    root = Path(project.resolved_project_root)
    before = _tree_digest(root)
    for name in reg.REGISTRY.layer_names:
        read(project, Address(layer=name))
    read(project, Address(layer="swc", element="ExampleSWC"))
    assert _tree_digest(root) == before


def test_a_read_writes_no_audit_record(project: Any) -> None:  # noqa: F811 - the imported fixture
    read(project, Address(layer="swc", element="ExampleSWC"))
    assert not (Path(project.resolved_dist_root) / "audit.jsonl").exists()


# The engine seam: unscoped, and refusing what an address cannot express


REQUEST = {"operation": "read", "address": {"layer": "swc", "element": "ExampleSWC"}}


@pytest.mark.parametrize("approved_scope", [None, [], [{"operation": "update", "address": {"layer": "tasks"}}]])
def test_a_read_needs_no_scope_and_no_scope_changes_its_answer(tmp_path: Path, approved_scope: Any) -> None:
    project = vector_project(tmp_path)  # noqa: F811 - shadows the imported fixture
    unscoped = handle_request(REQUEST, project=project, host=HostChannel(approved_scope=None))
    assert handle_request(REQUEST, project=project, host=HostChannel(approved_scope=approved_scope)) == unscoped


def test_the_engine_dispatches_a_read_to_this_module(tmp_path: Path) -> None:
    project = vector_project(tmp_path)  # noqa: F811 - shadows the imported fixture
    assert handle_request(REQUEST, project=project) == read(project, Address.from_json(REQUEST["address"]))


@pytest.mark.parametrize(
    "address",
    ["model/swc/example/ExampleSWC.yaml", {"layer": "swc", "element": "../../etc/passwd"}],
    ids=["storage-path", "traversal-identity"],
)
def test_the_seam_refuses_what_an_address_cannot_express(tmp_path: Path, address: Any) -> None:
    # Pass A answers both shapes with `schema-violation` before this module runs.
    project = vector_project(tmp_path)  # noqa: F811 - shadows the imported fixture
    answer = handle_request({"operation": "read", "address": address}, project=project)
    assert answer["response"] == "error"
    assert answer["error"] == "schema-violation"
    assert answer["failure_class"] == "invalid"
    # The address model refuses it on its own too.
    with pytest.raises(AddressError):
        Address.from_json(address)


# The form: the default table, the override, and the echo


def _resolution(snapshot: Any, address: Address) -> Any:
    return resolve(address, snapshot, registry=reg.current(), placement={"group": "example"})


@pytest.mark.parametrize(
    ("address", "expected", "shape"),
    [
        (Address(layer="swc"), "summary", "a layer"),
        (
            Address(layer="swc", element="ExampleSWC", path=(FieldStep("ports"),)),
            "summary",
            "a collection field",
        ),
        (Address(layer="swc", element="ExampleSWC"), "full", "an element"),
        (Address(layer="swc", element="ExampleSWC", path=(FieldStep("type"),)), "full", "a scalar field"),
        (
            Address(layer="swc", element="ExampleSWC", path=(FieldStep("ports"), MemberStep("pOut"))),
            "full",
            "a collection member",
        ),
        (
            Address(layer="swc", element="ExampleSWC", path=(FieldStep("memory"), KeyStep("RAM0"))),
            "full",
            "a map entry",
        ),
    ],
    ids=["layer", "collection", "element", "scalar", "member", "entry"],
)
def test_the_default_form_is_the_one_the_address_shape_declares(
    snapshot: Any, address: Address, expected: str, shape: str
) -> None:
    # On the pure function and on the answer, so a served default cannot drift from the table.
    assert default_form(address, _resolution(snapshot, address)) == expected, shape
    assert read_answer(snapshot, address).form == expected, shape


@pytest.mark.parametrize("form", FORMS)
def test_an_explicit_form_overrides_the_default_at_a_layer_address(snapshot: Any, form: str) -> None:
    assert read_answer(snapshot, Address(layer="swc"), form=form).form == form


def test_an_explicit_summary_narrows_an_element_the_default_answers_in_full(snapshot: Any) -> None:
    address = Address(layer="swc", element="ExampleSWC")
    full = read_answer(snapshot, address)
    summary = read_answer(snapshot, address, form="summary")

    assert full.form == "full"
    assert summary.form == "summary"
    assert set(summary.value) < set(full.value)
    # The width went and the depth stayed: kept keys carry the full values, the collection its count.
    assert summary.value["name"] == full.value["name"]
    assert summary.value["group"] == full.value["group"]
    assert summary.value["ports"] == len(full.value["ports"])


def test_an_explicit_full_widens_a_collection_the_default_summarizes(snapshot: Any) -> None:
    address = Address(layer="swc", element="ExampleSWC", path=(FieldStep("ports"),))
    assert read_answer(snapshot, address).form == "summary"
    assert read_answer(snapshot, address, form="full").value == [
        {
            "name": "pOut",
            "direction": "provide",
            "interface": "IExample",
            "observed_interface": None,
            "description": "Example output port providing data",
            "measures": {},
            "com_specs": [],
            "satisfies": [],
            "uuid": "27fbd23e-083e-4b83-8e7d-1d2f0cbb9c36",
        }
    ]


@pytest.mark.parametrize(
    ("address", "shape"),
    [
        (Address(layer="swc", element="ExampleSWC"), "an element"),
        (Address(layer="swc", element="ExampleSWC", path=(FieldStep("type"),)), "a scalar field"),
        (Address(layer="swc", element="ExampleSWC", path=(FieldStep("memory"), KeyStep("RAM0"))), "a map entry"),
    ],
    ids=["element", "scalar", "entry"],
)
def test_index_at_an_address_that_indexes_nothing_is_answered_and_echoed_as_full(
    snapshot: Any, address: Address, shape: str
) -> None:
    # Where there is no collection to name, the answer is the full one and the echo says `full`
    # rather than claiming a narrowing that did not happen.
    indexed = read_answer(snapshot, address, form="index")
    assert indexed.form == "full", shape
    assert indexed.value == read_answer(snapshot, address, form="full").value, shape


def test_a_summary_of_a_scalar_is_the_scalar_and_is_echoed_as_full(snapshot: Any) -> None:
    address = Address(layer="swc", element="ExampleSWC", path=(FieldStep("type"),))
    assert read_answer(snapshot, address, form="summary") == read_answer(snapshot, address, form="full")


def test_the_response_echoes_the_form_it_answered_in(project: Any) -> None:  # noqa: F811 - the imported fixture
    assert read(project, Address(layer="swc"))["form"] == "summary"
    assert read(project, Address(layer="swc"), form="full")["form"] == "full"
    assert read(project, Address(layer="swc"), form="index")["form"] == "index"


def test_a_collection_index_is_served_and_echoed_through_the_whole_read_path(project: Any) -> None:  # noqa: F811 - the imported fixture
    """``index`` at a COLLECTION, end to end: the ``{count, identities}`` value and echo a client sees.

    The step a hub component's ``ports`` read rests on once the summary is too wide.
    """
    address = Address(layer="swc", element="ExampleSWC", path=(FieldStep("ports"),))
    response = read(project, address, form="index")

    assert response["form"] == "index"
    assert response["address"] == address.to_json()
    assert response["value"] == {"count": 1, "identities": ["pOut"]}


@pytest.mark.parametrize("layer_name", reg.REGISTRY.layer_names)
def test_the_three_forms_answer_one_layer_in_one_order(snapshot: Any, layer_name: str) -> None:
    # The hint chain is walkable only if the layer does not reshuffle under a client.
    layer = reg.REGISTRY.layer(layer_name)
    identity = layer.identity_field
    full = [element[identity] for element in read_value(snapshot, Address(layer=layer_name), form="full")]
    summary = [element[identity] for element in read_value(snapshot, Address(layer=layer_name), form="summary")]
    index = read_value(snapshot, Address(layer=layer_name), form="index")

    assert summary == full
    assert index["identities"] == full
    assert index["count"] == len(full)


# The clause the width mechanism must not break


#: The recorded row spans two layers, compared in the order the kind rank put them, base types first.
LAYERS_THIS_ROW_SPANS: dict[str, tuple[str, ...]] = {"implementation_types": ("base_types", "implementation_types")}


@pytest.mark.parametrize("layer_name", sorted(BASIC_FULL_LAYER_DIGESTS))
def test_the_full_form_is_byte_identical_to_the_recorded_answer(layer_name: str) -> None:
    """``examples/basic`` against recorded digests, re-recorded for a model change, never a width change.

    A recorded digest, not a re-derivation, which would pass however the full form moved.
    """
    snapshot = load_snapshot(str(BASIC_MODEL_ROOT))
    value = [
        element
        for spanned in LAYERS_THIS_ROW_SPANS.get(layer_name, (layer_name,))
        for element in read_value(snapshot, Address(layer=spanned), form="full")
    ]
    serialized = json.dumps(value, ensure_ascii=False).encode("utf-8")
    assert hashlib.sha256(serialized).hexdigest() == BASIC_FULL_LAYER_DIGESTS[layer_name]


def test_a_layer_summary_is_a_fraction_of_its_full_answer_on_a_wide_model(
    wide_model: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The width reduction, on the fixture wide enough for it to matter.

    A ratio, not a byte count, so an unrelated new field does not fail this test. The budget is
    raised out of the way: the fixture is wide because its full read does not fit
    (``test_editing_budget.py``'s subject), and measuring a width needs the answer to exist.
    """
    monkeypatch.setattr("swcraft_tools.editing.read.RESPONSE_BUDGET_WIRE_BYTES", 100_000_000)
    snapshot = load_snapshot(str(wide_model))
    sizes = {
        form: len(json.dumps(read_value(snapshot, Address(layer="swc"), form=form), ensure_ascii=False).encode("utf-8"))
        for form in FORMS
    }
    assert sizes["summary"] * 10 < sizes["full"]
    assert sizes["index"] < sizes["summary"]


# The form at the engine seam


@pytest.mark.parametrize("form", FORMS)
def test_the_engine_threads_the_requested_form_through(tmp_path: Path, form: str) -> None:
    project = vector_project(tmp_path)  # noqa: F811 - shadows the imported fixture
    request = {"operation": "read", "address": {"layer": "swc"}, "form": form}
    answer = handle_request(request, project=project)
    assert answer["form"] == form
    assert answer == read(project, Address(layer="swc"), form=form)


@pytest.mark.parametrize("form", ["summarised", "FULL", "", 7, None, ["summary"]], ids=repr)
def test_an_unknown_form_is_refused_before_the_model_is_read(tmp_path: Path, form: Any) -> None:
    # Including `None`: `$defs/readForm` is a closed enum without `null`; "the default" omits the key.
    project = vector_project(tmp_path)  # noqa: F811 - shadows the imported fixture
    answer = handle_request({"operation": "read", "address": {"layer": "swc"}, "form": form}, project=project)
    assert answer["response"] == "error"
    assert answer["error"] == "schema-violation"
    assert answer["failure_class"] == "invalid"


# One misplaced file on the default path


def _misplaced_project(tmp_path: Path) -> Any:
    """A project whose SWC layer holds one component two directories deep (``group: "a/b"``, unpublishable)."""
    project = vector_project(tmp_path)  # noqa: F811 - shadows the imported fixture
    swc_dir = Path(project.resolved_model_root) / "swc"
    misplaced = next(swc_dir.rglob("ExampleConsumerSWC.yaml"))
    moved = swc_dir / "a" / "b" / misplaced.name
    moved.parent.mkdir(parents=True, exist_ok=True)
    misplaced.rename(moved)
    return project


def test_one_misplaced_file_refuses_the_layers_default_answer_as_it_refuses_its_full_one(tmp_path: Path) -> None:
    """One misplaced file refuses the layer's default answer as it refuses its full one.

    The summary shares ``_layer_rows`` with the full read: same code, address and message, rather
    than dropping the element and answering a count the model does not have.
    """
    project = _misplaced_project(tmp_path)  # noqa: F811 - shadows the imported fixture
    address = {"layer": "swc"}
    default = handle_request({"operation": "read", "address": address}, project=project)
    assert default["response"] == "error"
    assert (default["error"], default["failure_class"]) == ("schema-violation", "invalid")
    assert default["addresses"] == [{"layer": "swc", "element": "ExampleConsumerSWC", "path": [{"field": "group"}]}]

    full = handle_request({"operation": "read", "address": address, "form": "full"}, project=project)
    summary = handle_request({"operation": "read", "address": address, "form": "summary"}, project=project)
    assert default == full == summary


def test_the_index_of_a_layer_with_a_misplaced_file_still_answers(tmp_path: Path) -> None:
    """``index`` carries no ``group``: a misplaced file does not refuse it, so the chain's last step stays walkable."""
    answer = handle_request(
        {"operation": "read", "address": {"layer": "swc"}, "form": "index"},
        project=_misplaced_project(tmp_path),
    )
    assert answer["response"] == "read"
    assert answer["value"] == {"count": 2, "identities": ["ExampleConsumerSWC", "ExampleSWC"]}


# An identity out of an index IS an address step, over every declared collection


@pytest.fixture(scope="module")
def basic_snapshot() -> Any:
    """``examples/basic``, the widest shipped model in declared collections."""
    return load_snapshot(str(BASIC_MODEL_ROOT))


def _round_trip_collections(snapshot: Any, registry: reg.Registry) -> set[str]:
    """Replay every identity of every collection this model reaches, as its own address.

    Depth-first from every element: each identity is wrapped in its step (``key`` for a map entry,
    ``member`` for a list member) and read; nested collections and required-object fields are
    reached at the address a client would walk. Returns the ``kind.field`` names exercised, so the
    caller can state what the fixture did not reach.
    """
    reached: set[str] = set()

    def walk(model: Any, kind: reg.ElementKindDescriptor, address: Address) -> None:
        for field in kind.fields:
            attribute = attribute_for(type(model), field.name)
            if attribute is None:
                continue
            value = getattr(model, attribute, None)
            here = replace(address, path=(*address.path, FieldStep(field.name)))
            if field.collection is None:
                if field.element_kind is not None and isinstance(value, BaseModel):
                    walk(value, registry.element_kind(field.element_kind), here)
                continue
            is_map = isinstance(value, Mapping)
            if value:
                reached.add(f"{kind.kind}.{field.name}")
                served = read_value(snapshot, here, form="index")
                assert served["count"] == len(value), here
                for identity in served["identities"]:
                    step: KeyStep | MemberStep = KeyStep(identity) if is_map else MemberStep(identity)
                    member = replace(here, path=(*here.path, step))
                    # The address resolves and a list member's answer carries the identity back
                    # under `member_matches`; a map entry repeats its key nowhere, so the read suffices.
                    answer = read_value(snapshot, member, form="full")
                    assert is_map or member_matches(answer, field.collection, identity), member
            for item in (value.values() if is_map else value) or ():
                if not isinstance(item, BaseModel):
                    continue
                member_kind = registry.kind_of_model(type(item))
                if member_kind is None:  # pragma: no cover - every shipped member kind is declared
                    continue
                nested = replace(here, path=(*here.path, MemberStep(member_identity_of(item, field.collection))))
                walk(item, member_kind, nested)

    for layer in registry.layers:
        for element in snapshot.state[layer.name]:
            walk(
                element,
                registry.kind_of_model(type(element)),
                Address(layer=layer.name, element=getattr(element, layer.identity_field)),
            )
    return reached


def test_an_identity_out_of_an_index_addresses_the_member_it_names(basic_snapshot: Any) -> None:
    """The index's identities are address steps.

    A composite identity is published as an object, as ``member_matches`` and ``$defs/pathStep`` require; a JSON
    array would replay as ``broken-reference``.
    ``address.member_identity_of`` is the inverse of ``member_matches``; this asserts that over every
    declared collection.

    Does not reach: the collections ``examples/basic`` declares no owner for (asserted below as the
    exact remainder); the wire (``test_editing_budget.py``); whether an index fits a budget.
    """
    registry = reg.current()
    reached = _round_trip_collections(basic_snapshot, registry)
    declared = {
        f"{kind.kind}.{field.name}"
        for kind in registry.kinds.values()
        for field in kind.fields
        if field.collection is not None
    }

    assert reached, "the walk must reach something, or the oracle passes by visiting nothing"
    assert declared - reached == {
        "enum.literals",
        "record.fields",
        "runnable.reads",
        "runnable.writes",
        "runnable.calls",
        "composition.ports",
        "composition.delegations",
        "port.measures",
        "port.com_specs",
        "timing_event.disabled_modes",
        # `examples/basic` declares no data-received event.
        "data_event.disabled_modes",
        "mapping_set.maps",
        "swc.data_type_mappings",
        "implementation_record.elements",
        "texttable.entries",
        "external_interface.operations",
        "external_interface.data_elements",
        # Only the two components carry a link.
        "port.satisfies",
        "runnable.satisfies",
        "composition.satisfies",
        "sender_receiver.satisfies",
        "client_server.satisfies",
        "external_interface.satisfies",
        "task.satisfies",
        "processor.satisfies",
        "core.satisfies",
        "memory.satisfies",
        # `examples/basic` declares no inter-runnable variable
        "swc.variables",
        "runnable.reads_variables",
        "runnable.writes_variables",
        # nor an exclusive area
        "swc.exclusive_areas",
        "runnable.can_enter",
        "runnable.runs_inside",
        "partition.satisfies",
        "requirement.derived_from",
        # Its requirements are the architecture's, which hold no delivered field.
        "requirement.delivered",
    }, (
        "`examples/basic` declares no `enum`, no `record` and no implementation record (contract "
        "`7.8.0`), none of its runnables declares an "
        "access, its root composition declares members but neither a boundary port "
        "nor a delegation (a flat project has nothing to delegate to), none of "
        "its ports declares a coexistence measure (a project that rates nothing has "
        "no finding for one to answer) or a com-spec entry, none of its timing events disables a "
        "mode (contract `7.11.0` — both record what the model states beyond the silent value, and "
        "this model states nothing), and it declares no mapping set at all (contract `7.0.0` — "
        "its interfaces are typed by implementation types, so its `data_types/mapping_sets/` directory is "
        "present and empty, which is legal, and no component names a set), and no compu method (contract "
        "`8.0.0`'s elements -- its `data_types/compu_methods/` directory is present and empty, which is legal), "
        "and no external interface stub (contract `8.0.0`'s stub lists), and its one trace link sits on each "
        "component itself -- no port, runnable, composition, interface, task or hardware element satisfies a "
        "requirement, and the requirement derives from none (contract `11.0.0`; `swc.satisfies` is walked). "
        "`composition.members` left this remainder with that migration and is walked now; the "
        "remaining `field`-strategy collections are exercised by the siblings the walk does reach, "
        "the `composite` ones by `task.runnables` and `sequence.steps`, and the `whole_value` MAP "
        "by `swc.memory`, which the walk does reach"
    )

    # Independent of the fixture's elements: every (strategy, container) pair the registry declares
    # was walked.
    def combinations(names: set[str]) -> set[tuple[str, str]]:
        return {
            (field.collection.member_identity, field.collection.kind)
            for kind in registry.kinds.values()
            for field in kind.fields
            if field.collection is not None and f"{kind.kind}.{field.name}" in names
        }

    assert combinations(reached) == combinations(declared)


# The filter: `where`
#
# Most cases address `hardware`, the one `examples/basic` layer whose elements are of different
# kinds: `processor` declares neither `threshold` nor `size`, `core` declares `threshold` and an
# optional `hw_id` that `CORE0` leaves empty, `memory` both plus `type`. So "not declared" and
# "declared and empty" (`exists` versus `equals: null`) are both present at one address.


def _filtered(project: Any, address: dict[str, Any], where: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:  # noqa: F811 - the imported fixture
    """One filtered read through the engine seam, as a client sends it."""
    request = {"operation": "read", "address": address, "where": where} | extra
    return handle_request(request, project=project)


def _names(answer: dict[str, Any]) -> list[Any]:
    return [element["name"] for element in answer["value"]]


def test_an_equality_clause_selects_the_elements_carrying_that_value(project: Any) -> None:  # noqa: F811 - the imported fixture
    # The discriminator, which is what a client filters a mixed layer by.
    assert _names(_filtered(project, {"layer": "hardware"}, [{"field": "kind", "equals": "core"}])) == ["CORE0"]


def test_an_equality_clause_reads_a_scalar_of_any_declared_type(project: Any) -> None:  # noqa: F811 - the imported fixture
    # A number compared canonically: `0.8` is `RAM0.threshold`'s alone.
    assert _names(_filtered(project, {"layer": "hardware"}, [{"field": "threshold", "equals": 0.8}])) == ["RAM0"]


def test_an_equality_clause_reads_a_placement_field(snapshot: Any) -> None:
    """``group`` is filterable although no element carries it (placement metadata, ``placement_of``)."""
    matched = read_value(snapshot, Address(layer="swc"), where=(WhereClause(field="group", equals="example"),))
    assert [element["name"] for element in matched] == ["ExampleConsumerSWC", "ExampleSWC"]
    assert read_value(snapshot, Address(layer="swc"), where=(WhereClause(field="group", equals="other"),)) == []


def test_an_exists_clause_selects_both_ways(project: Any) -> None:  # noqa: F811 - the imported fixture
    assert _names(_filtered(project, {"layer": "hardware"}, [{"field": "threshold", "exists": True}])) == [
        "CORE0",
        "RAM0",
    ]
    assert _names(_filtered(project, {"layer": "hardware"}, [{"field": "threshold", "exists": False}])) == [
        "CPU",
        "PARTITION0",
    ]


def test_a_field_not_declared_by_a_kind_and_one_declared_but_empty_are_told_apart(project: Any) -> None:  # noqa: F811 - the imported fixture
    """``hw_id`` is ``core``'s alone: every element answers ``exists: false``, only ``CORE0`` ``equals: null``."""
    assert _names(_filtered(project, {"layer": "hardware"}, [{"field": "hw_id", "exists": False}])) == [
        "CPU",
        "CORE0",
        "RAM0",
        "PARTITION0",
    ]
    assert _names(_filtered(project, {"layer": "hardware"}, [{"field": "hw_id", "equals": None}])) == ["CORE0"]


def test_clauses_are_and_composed(project: Any) -> None:  # noqa: F811 - the imported fixture
    both = [{"field": "threshold", "exists": True}, {"field": "type", "equals": "RAM"}]
    assert _names(_filtered(project, {"layer": "hardware"}, both)) == ["RAM0"]
    # Neither clause alone selects that set, so the conjunction is doing the work.
    assert _names(_filtered(project, {"layer": "hardware"}, both[:1])) == ["CORE0", "RAM0"]


def test_the_empty_result_is_an_answer_and_not_a_refusal(project: Any) -> None:  # noqa: F811 - the imported fixture
    """An empty result is a fact about the model; ``unknown-field`` says the question was wrong."""
    answer = _filtered(project, {"layer": "hardware"}, [{"field": "kind", "equals": "gpu"}])
    assert answer["response"] == "read"
    assert answer["value"] == []
    assert answer["form"] == "summary"


def test_a_collection_address_filters_its_members(project: Any) -> None:  # noqa: F811 - the imported fixture
    address = {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "ports"}]}
    provided = _filtered(project, address, [{"field": "direction", "equals": "provide"}])
    assert [member["name"] for member in provided["value"]] == ["pOut"]
    assert _filtered(project, address, [{"field": "direction", "equals": "require"}])["value"] == []


def test_the_response_echoes_the_filter_only_when_there_was_one(project: Any) -> None:  # noqa: F811 - the imported fixture
    where = [{"field": "kind", "equals": "core"}]
    assert _filtered(project, {"layer": "hardware"}, where)["where"] == where
    assert "where" not in handle_request({"operation": "read", "address": {"layer": "hardware"}}, project=project)


# The refusals


def test_an_undeclared_field_is_unknown_field(project: Any) -> None:  # noqa: F811 - the imported fixture
    answer = _filtered(project, {"layer": "swc"}, [{"field": "safety_level", "exists": True}])
    assert answer["error"] == "unknown-field"
    assert answer["failure_class"] == "invalid"
    assert "safety_level" in answer["message"]
    # The address the client sent: a clause is not a path step.
    assert answer["addresses"] == [{"layer": "swc"}]


def test_an_undeclared_field_is_refused_before_any_element_is_tested(project: Any) -> None:  # noqa: F811 - the imported fixture
    # The third clause is the bad one: a request is refused whole, never after a partial pass.
    answer = _filtered(
        project,
        {"layer": "hardware"},
        [
            {"field": "kind", "equals": "core"},
            {"field": "threshold", "exists": True},
            {"field": "voltage", "equals": 5},
        ],
    )
    assert answer["error"] == "unknown-field"
    assert "voltage" in answer["message"]


def test_a_clause_on_a_collection_field_is_schema_violation_naming_its_own_address(project: Any) -> None:  # noqa: F811 - the imported fixture
    answer = _filtered(project, {"layer": "swc"}, [{"field": "ports", "equals": 1}])
    assert answer["error"] == "schema-violation"
    assert "'field': 'ports'" in answer["message"], "the message says where to ask the question instead"
    # A hint never changes the address, so descending into the collection is the client's move.
    assert "hints" not in answer


@pytest.mark.parametrize(
    ("address", "shape"),
    [
        ({"layer": "swc", "element": "ExampleSWC"}, "element"),
        ({"layer": "swc", "element": "ExampleSWC", "path": [{"field": "type"}]}, "scalar field"),
        ({"layer": "swc", "element": "ExampleSWC", "path": [{"field": "ports"}, {"member": "pOut"}]}, "member"),
        ({"layer": "swc", "element": "ExampleSWC", "path": [{"field": "memory"}, {"key": "RAM0"}]}, "map entry"),
    ],
    ids=("element", "scalar-field", "member", "map-entry"),
)
def test_a_filter_at_an_address_that_names_one_thing_is_schema_violation(
    project: Any,  # noqa: F811 - the imported fixture
    address: dict[str, Any],
    shape: str,
) -> None:
    """The four shapes with no set to select from refuse a filter, naming the shape; ``where`` is no address step."""
    answer = _filtered(project, address, [{"field": "type", "exists": True}])
    assert answer["error"] == "schema-violation", shape
    assert answer["addresses"] == [address]


def test_a_collection_of_plain_values_declares_no_field_to_filter_by(project: Any) -> None:  # noqa: F811 - the imported fixture
    """A ``whole_value`` string list (``memory.accessible``) has no member kind: every clause is ``unknown-field``."""
    address = {"layer": "hardware", "element": "RAM0", "path": [{"field": "accessible"}]}
    answer = _filtered(project, address, [{"field": "name", "exists": True}])
    assert answer["error"] == "unknown-field"
    # No `member_kinds` is no field to filter by; the message is asserted in full below.
    assert "declares no field to filter by" in answer["message"]


def test_a_map_collection_declares_no_field_to_filter_by_either(project: Any) -> None:  # noqa: F811 - the imported fixture
    """``swc.memory``, the one shipped map, takes the same answer by its own code path.

    It declares no ``member_kinds``, so every clause is refused before ``select``'s map branch runs:
    this is the assertion the ``pragma`` there cites.
    """
    address = {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "memory"}]}
    for clause in ({"field": "RAM0", "exists": True}, {"field": "name", "equals": "RAM0"}):
        answer = _filtered(project, address, [clause])
        assert answer["error"] == "unknown-field", clause
        assert answer["addresses"] == [address]
        assert "declares no field to filter by" in answer["message"], clause


def test_the_filter_refusal_names_the_vocabulary_the_address_actually_has(project: Any) -> None:  # noqa: F811 - the imported fixture
    """The advice branches with the noun phrase, because it holds at one shape only.

    At a layer address the filterable kinds are the top-level ones, so the advice points at
    ``member_only``; at a collection address ``filter_kinds`` answers the member kinds, which ARE the
    ``member_only`` ones, so that advice would be false. All four collection-shaped addresses (with
    member kinds, the ``whole_value`` list, the map, the ``members`` slice) take the collection
    message.

    Does not reach whether ``discover`` publishes ``member_kinds`` for the collection (it does not for
    the ``whole_value`` lists or the map, which the message's second half says).
    """
    ports = {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "ports"}]}
    plain = {"layer": "hardware", "element": "RAM0", "path": [{"field": "accessible"}]}
    mapping = {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "memory"}]}
    clause = [{"field": "nope", "exists": True}]

    collections = [_filtered(project, address, clause) for address in (ports, plain, mapping)]
    collections.append(member_slice_read(project, {"layer": "swc"}, "ports", where=clause))
    for answer in collections:
        assert answer["error"] == "unknown-field"
        assert answer["message"] == (
            "'nope' is not a declared field of any member kind of this collection; the vocabulary here "
            "is the declared fields of the kinds `discover` publishes as this collection's "
            "`member_kinds`, and a collection that publishes none holds plain values and declares no "
            "field to filter by"
        )
        # The layer's advice would be false here: `port` IS `member_only`.
        assert "member_only" not in answer["message"]

    at_layer = _filtered(project, {"layer": "swc"}, clause)
    assert at_layer["error"] == "unknown-field"
    assert at_layer["message"] == (
        "'nope' is not a declared field of any top-level element kind of layer 'swc'; `discover` "
        "publishes the field vocabulary a filter may name, marking the kinds a filter here cannot "
        "reach with `member_only`"
    )


# The filter against the form and the budget


@pytest.mark.parametrize("form", FORMS)
def test_the_filter_runs_before_the_form_in_every_form(project: Any, form: str) -> None:  # noqa: F811 - the imported fixture
    """The filter runs before the form: ``index``'s ``count`` is the slice's; after it ``threshold`` is not visible."""
    where = [{"field": "threshold", "exists": True}]
    answered = _filtered(project, {"layer": "hardware"}, where, form=form)
    assert answered["form"] == form
    if form == "index":
        assert answered["value"] == {"count": 2, "identities": ["CORE0", "RAM0"]}
    else:
        assert [element["name"] for element in answered["value"]] == ["CORE0", "RAM0"]


def test_a_filtered_answer_is_measured_as_the_response_that_carries_it(project: Any) -> None:  # noqa: F811 - the imported fixture
    """The measure is the real ``readResponse`` envelope, echoed clause included, larger than the unfiltered value."""
    address = Address(layer="hardware")
    where = (WhereClause(field="threshold", exists=True),)
    value = read_value(load_snapshot(str(BASIC_MODEL_ROOT)), address, where=where)
    with_echo = measure_response(value, address, "summary", clauses=ReadClauses(where=where))
    assert with_echo == measure(
        {
            "response": "read",
            "address": {"layer": "hardware"},
            "form": "summary",
            "where": [{"field": "threshold", "exists": True}],
            "value": value,
        }
    )
    assert with_echo > measure_response(value, address, "summary")


def test_a_slice_answers_where_the_whole_layer_is_refused(wide_model: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """One address refused whole and answered as a slice under the same, lowered, budget."""
    monkeypatch.setattr("swcraft_tools.editing.read.RESPONSE_BUDGET_WIRE_BYTES", 20_000)
    snapshot = load_snapshot(str(wide_model))
    with pytest.raises(OverBudget):
        read_value(snapshot, Address(layer="swc"), form="full")

    sliced = read_value(snapshot, Address(layer="swc"), form="full", where=(WhereClause(field="name", equals="S0"),))
    assert [element["name"] for element in sliced] == ["S0"]


def test_every_hint_of_a_filtered_refusal_replays_the_same_filter(
    wide_model: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hint changes the width alone: dropping the ``where`` would offer the whole layer where a slice did not fit."""
    monkeypatch.setattr("swcraft_tools.editing.read.RESPONSE_BUDGET_WIRE_BYTES", 800)
    snapshot = load_snapshot(str(wide_model))
    where = (WhereClause(field="group", equals="wide"),)
    with pytest.raises(OverBudget) as refused:
        read_value(snapshot, Address(layer="swc"), form="full", where=where)

    hints = refused.value.hints
    assert hints, "the chain is two steps deep on every layer"
    assert all(hint.where == where for hint in hints)
    assert all(hint.address == Address(layer="swc") for hint in hints)


# The vocabulary is the registry's, not a table here


@pytest.mark.parametrize("layer_name", reg.REGISTRY.layer_names)
def test_every_declared_scalar_field_of_every_layer_is_filterable(snapshot: Any, layer_name: str) -> None:
    """Every non-collection field of every top-level kind is accepted by an ``exists`` clause.

    Asked of the contract, so a new field is covered when declared. Does not reach a field of a kind
    no ``examples/basic`` element has: accepted, selecting nothing.
    """
    layer = reg.REGISTRY.layer(layer_name)
    names = {field.name for kind in layer.top_level_kinds for field in kind.fields if field.collection is None}
    assert names, f"'{layer_name}' declares no scalar field, so this case would assert nothing"
    for name in sorted(names):
        # No refusal is the assertion; what it selects is the model's business.
        read_value(snapshot, Address(layer=layer_name), where=(WhereClause(field=name, exists=True),))


def test_the_filters_vocabulary_is_discovers_kinds_minus_the_member_only_ones(project: Any, snapshot: Any) -> None:  # noqa: F811 - the imported fixture
    """``filter_kinds`` answers the kinds ``discover`` publishes without ``member_only``.

    A discovery response carries every element kind, marking file-less ones ``member_only``; a layer
    address filters over the top-level ones. The expected set comes from a real discovery response,
    not from ``layer.top_level_kinds``, the expression under test.

    Does not reach fields: a field only a member-only kind declares (``runnable.events``) is
    published under ``swc`` and refused at the ``swc`` layer address, the limitation
    :func:`~swcraft_tools.editing.read.filter_kinds` records.
    """
    registry = reg.current()
    published = {facts["layer"]: facts["element_kinds"] for facts in discover(project)["layers"]}

    layer = registry.layer("implementation_types")
    resolution = resolve(Address(layer="implementation_types"), snapshot, registry=registry)
    filterable = [kind.kind for kind in filter_kinds(resolution, "layer", layer, registry)]
    assert filterable == [kind["kind"] for kind in published["implementation_types"] if not kind.get("member_only")]
    # The sets differ (`discover` names the member kinds too), so the line above asserts something.
    assert len(published["implementation_types"]) > len(filterable)
    assert [kind.kind for kind in registry.layer("swc").top_level_kinds] == [
        kind["kind"] for kind in published["swc"] if not kind.get("member_only")
    ]

    ports = Address(layer="swc", element="ExampleSWC", path=(FieldStep("ports"),))
    collection = resolve(ports, snapshot, registry=registry)
    assert [kind.kind for kind in filter_kinds(collection, "collection", None, registry)] == ["port"]
    # And a collection's vocabulary is a kind `discover` publishes as member-only.
    assert "port" in {kind["kind"] for kind in published["swc"] if kind.get("member_only")}


# The contract-extension fixture


def test_a_field_declared_only_by_an_extension_contract_is_filterable(tmp_path: Path) -> None:
    """A newly declared field is filterable with no registration.

    The synthetic layer exists in this process alone
    (``packages/tools/tests/fixtures/contracts/model-contract/fixtures/synthetic-layer.json``) and nothing
    under ``packages/tools/src/swcraft_tools/`` names it (``test_synthetic_flow_through.py`` asserts it),
    so its fields are filterable only because :func:`~swcraft_tools.editing.read.filter_kinds` reads the registry.

    Does not reach a field type no shipped kind uses: the filter compares through
    :func:`~swcraft_tools.editing.address.canonical_value`, so a type reducing to no JSON scalar is
    compared as a repr.
    """
    root = fixtures.build_fixture(tmp_path / "eleven", "discover-project-all-layers-present")
    synthetic = Path(root) / "model" / "synthetic"
    synthetic.mkdir(parents=True, exist_ok=True)
    for name, title in (("S1", "One"), ("S2", "Two")):
        (synthetic / f"{name}.yaml").write_text(
            f"name: {name}\ntitle: {title}\ncomposition: VehicleTop\n", encoding="utf-8", newline="\n"
        )

    with use_registry(merged_registry()):
        registry = reg.current()
        eleventh = load_snapshot(str(Path(root) / "model"))
        by_title = read_value(
            eleventh,
            Address(layer="synthetic"),
            form="full",
            where=(WhereClause(field="title", equals="Two"),),
            registry=registry,
        )
        by_reference = read_value(
            eleventh,
            Address(layer="synthetic"),
            form="full",
            where=(WhereClause(field="composition", equals="VehicleTop"),),
            registry=registry,
        )
        with pytest.raises(UnknownFilterField):
            read_value(
                eleventh,
                Address(layer="synthetic"),
                where=(WhereClause(field="colour", exists=True),),
                registry=registry,
            )

    assert [element["name"] for element in by_title] == ["S2"]
    assert [element["name"] for element in by_reference] == ["S1", "S2"]


def test_find_searches_a_layer_with_no_adapter_attribute_as_read_lists_it(tmp_path: Path) -> None:
    """``find`` reads elements by layer name out of ``snapshot.state``, as ``read`` does.

    Guards a search off the adapter attribute, which found nothing in a layer with no
    ``snapshotAttributes`` row while ``read`` listed both elements.
    """
    root = fixtures.build_fixture(tmp_path / "eleven", "discover-project-all-layers-present")
    synthetic = Path(root) / "model" / "synthetic"
    synthetic.mkdir(parents=True, exist_ok=True)
    for name in ("S1", "S2"):
        (synthetic / f"{name}.yaml").write_text(
            f"name: {name}\ntitle: T\ncomposition: VehicleTop\n", encoding="utf-8", newline="\n"
        )

    with use_registry(merged_registry()):
        listed = handle_request({"operation": "read", "address": {"layer": "synthetic"}, "form": "index"}, project=root)
        found = handle_request({"operation": "find", "names": ["S2"]}, project=root)

    assert listed["value"]["identities"] == ["S1", "S2"]
    (entry,) = found["results"]
    assert entry["candidates"][0]["address"] == {"layer": "synthetic", "element": "S2"}
    assert entry["candidates"][0]["tier"] == "exact"


# The page: `limit`/`after`, keyset, in the read order
#
# The partition tests address the data-type layers, whose read order and readers' order DIFFER: the
# seeded form (with the reference type `_seed_a_later_kind` adds) separates the kind rank from the
# identity sort; the shipped twelve-type form separates the ordinal sort from the alphabetical one
# (`int8` follows `int64`).


def _paged(project: Any, address: dict[str, Any], **extra: Any) -> dict[str, Any]:  # noqa: F811 - the imported fixture
    """One paged read through the engine seam, as a client sends it."""
    return handle_request({"operation": "read", "address": address} | extra, project=project)


def test_a_page_is_taken_in_the_addresses_own_published_order(tmp_path: Path) -> None:
    """Kind rank, then reader order, never the readers' order alone.

    A page in the readers' collation would answer ``AaaRef`` first, and a client walking pages and one
    reading the whole layer would see two sequences of one set.
    """
    project = vector_project(tmp_path, "read-data-types-layer")  # noqa: F811 - shadows the imported fixture
    _seed_a_later_kind(project)
    whole = _paged(project, {"layer": "implementation_types"}, form="index")["value"]["identities"]
    assert whole == ["VehicleSpeed_kph", "float32", LATER_KIND]

    first = _paged(project, {"layer": "implementation_types"}, form="index", limit=2)
    assert first["value"]["identities"] == ["VehicleSpeed_kph", "float32"]
    assert first["page"] == {"total": 3, "returned": 2, "truncated": True, "next": "float32"}


def test_the_shipped_layers_page_walk_reproduces_its_whole_answer(project: Any) -> None:  # noqa: F811 - the imported fixture
    """Twelve data types paged by three concatenate to the layer: none skipped or repeated, ``int8`` after ``int64``."""
    whole = _paged(project, {"layer": "implementation_types"}, form="index")["value"]["identities"]
    assert whole[4:8] == ["int16", "int32", "int64", "int8"]

    walked: list[Any] = []
    request: dict[str, Any] = {"form": "index", "limit": 3}
    while True:
        answer = _paged(project, {"layer": "implementation_types"}, **request)
        walked.extend(answer["value"]["identities"])
        assert answer["page"]["total"] == len(whole)
        if "next" not in answer["page"]:
            break
        request = {"form": "index", "limit": 3, "after": answer["page"]["next"]}
    assert walked == whole


def test_the_page_block_states_total_returned_truncated_and_next(project: Any) -> None:  # noqa: F811 - the imported fixture
    """The four figures, and the two places ``truncated`` is not ``next``.

    A whole set asked for as a page is ``truncated: false`` with no ``next``; the last page of a walk
    is ``truncated: true`` with no ``next``.
    """
    # The twelve implementation types.
    whole = _paged(project, {"layer": "implementation_types"}, form="index", limit=30)
    assert whole["page"] == {"total": 12, "returned": 12, "truncated": False}

    last = _paged(project, {"layer": "implementation_types"}, form="index", limit=3, after="uint32")
    assert last["value"]["identities"] == ["uint64", "uint8"]
    assert last["page"] == {"total": 12, "returned": 2, "truncated": True}

    past_the_end = _paged(project, {"layer": "implementation_types"}, form="index", limit=3, after="uint8")
    assert past_the_end["value"] == {"count": 0, "identities": []}
    assert past_the_end["page"] == {"total": 12, "returned": 0, "truncated": True}


def test_a_page_of_one_walks_the_whole_layer(project: Any) -> None:  # noqa: F811 - the imported fixture
    """The smallest legal page, which is where an off-by-one shows."""
    identities: list[Any] = []
    cursor: dict[str, Any] = {}
    answer: dict[str, Any] = {}
    for _step in range(12):
        answer = _paged(project, {"layer": "implementation_types"}, form="index", limit=1, **cursor)
        assert answer["page"]["returned"] == 1
        identities.extend(answer["value"]["identities"])
        cursor = {"after": answer["page"]["next"]} if "next" in answer["page"] else {}
    assert identities == _paged(project, {"layer": "implementation_types"}, form="index")["value"]["identities"]
    # The twelfth page ends the walk: `truncated` and no `next`, the client's terminating condition.
    assert answer["page"] == {"total": 12, "returned": 1, "truncated": True}
    assert cursor == {}


def test_the_page_runs_after_the_filter_so_total_counts_the_slice(project: Any) -> None:  # noqa: F811 - the imported fixture
    """``total`` is post-filter and pre-page: counting the layer would describe a different question."""
    # On `base_types`: `encoding` is a base type's field.
    answer = _paged(
        project,
        {"layer": "base_types"},
        form="index",
        where=[{"field": "encoding", "equals": "2C"}],
        limit=2,
    )
    assert answer["page"] == {"total": 4, "returned": 2, "truncated": True, "next": "int32_base"}
    assert answer["value"]["identities"] == ["int16_base", "int32_base"]
    assert answer["where"] == [{"field": "encoding", "equals": "2C"}]


@pytest.mark.parametrize("form", FORMS)
def test_the_page_runs_before_the_form_in_every_form(project: Any, form: str) -> None:  # noqa: F811 - the imported fixture
    """The page runs before the form: an ``index``'s ``count`` is the window's."""
    answer = _paged(project, {"layer": "implementation_types"}, form=form, limit=2)
    assert answer["form"] == form
    assert answer["page"]["returned"] == 2
    if form == "index":
        assert answer["value"] == {"count": 2, "identities": ["bool", "boolean"]}
    else:
        assert [element["name"] for element in answer["value"]] == ["bool", "boolean"]


def test_a_collection_address_pages_its_members(project: Any) -> None:  # noqa: F811 - the imported fixture
    address = {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "ports"}]}
    answer = _paged(project, address, limit=1)
    assert [member["name"] for member in answer["value"]] == ["pOut"]
    assert answer["page"] == {"total": 1, "returned": 1, "truncated": False}


def test_a_map_collection_pages_by_key_and_answers_a_map(tmp_path: Path) -> None:
    """``swc.memory``'s page is still a map: the key IS the identity, and the cursor."""
    project = vector_project(tmp_path)  # noqa: F811 - shadows the imported fixture
    element = Path(project.resolved_model_root) / "swc" / "example" / "ExampleSWC.yaml"
    element.write_text(
        element.read_text(encoding="utf-8").replace("  RAM0: 2048", "  RAM0: 2048\n  ROM0: 512"),
        encoding="utf-8",
        newline="\n",
    )
    address = {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "memory"}]}
    first = _paged(project, address, limit=1)
    assert first["value"] == {"RAM0": 2048}
    assert first["page"] == {"total": 2, "returned": 1, "truncated": True, "next": "RAM0"}

    second = _paged(project, address, limit=1, after="RAM0")
    assert second["value"] == {"ROM0": 512}
    assert second["page"] == {"total": 2, "returned": 1, "truncated": True}


def test_a_composite_identity_is_paged_as_an_object_and_replayed_as_one(tmp_path: Path) -> None:
    """A composite identity is paged as the object a ``member`` step accepts back, so a cursor replays verbatim."""
    project = vector_project(tmp_path)  # noqa: F811 - shadows the imported fixture
    task = Path(project.resolved_model_root) / "tasks" / "Task_10ms.yaml"
    # Inserted at the end of `runnables:`, before the task's own top-level `uuid:` line.
    text = task.read_text(encoding="utf-8")
    task.write_text(
        text.replace("\nuuid: ", "\n- swc: ExampleSWC\n  runnable: ExampleRun\nuuid: ", 1),
        encoding="utf-8",
        newline="\n",
    )
    address = {"layer": "tasks", "element": "Task_10ms", "path": [{"field": "runnables"}]}
    first = _paged(project, address, limit=1)
    cursor = first["page"]["next"]
    # All three keys, the absent selector `null`.
    assert cursor == {"swc": "ExampleConsumerSWC", "instance": None, "runnable": "ExampleConsumerRun"}

    second = _paged(project, address, limit=1, after=cursor)
    assert second["value"] == [{"swc": "ExampleSWC", "runnable": "ExampleRun"}]
    assert second["page"] == {"total": 2, "returned": 1, "truncated": True}


# The page refusals


def test_an_unknown_after_is_a_broken_reference(project: Any) -> None:  # noqa: F811 - the imported fixture
    """A cursor the set does not carry is a content miss, never ``unknown-field`` or a silently different window."""
    answer = _paged(project, {"layer": "implementation_types"}, limit=2, after="float128")
    assert answer["error"] == "broken-reference"
    assert answer["failure_class"] == "invalid"
    assert "float128" in answer["message"]
    assert answer["addresses"] == [{"layer": "implementation_types"}]


@pytest.mark.parametrize(
    "address",
    [
        {"layer": "swc", "element": "ExampleSWC"},
        {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "type"}]},
        {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "ports"}, {"member": "pOut"}]},
        # The fourth single-thing shape, reached by the filter and member-slice matrices too.
        {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "memory"}, {"key": "RAM0"}]},
    ],
    ids=["element", "scalar-field", "member", "map-entry"],
)
def test_a_page_at_an_address_that_names_one_thing_is_schema_violation(project: Any, address: dict[str, Any]) -> None:  # noqa: F811 - the imported fixture
    """A page windows a set; ignoring the ``limit`` at one thing would tell a client it was applied."""
    answer = _paged(project, address, limit=2)
    assert answer["error"] == "schema-violation"
    assert answer["failure_class"] == "invalid"
    assert "`limit`" in answer["message"]
    assert answer["addresses"] == [address]


def test_a_page_refusal_names_the_page_and_not_the_filter(project: Any) -> None:  # noqa: F811 - the imported fixture
    """A page refusal and a filter refusal share a code, and the message keeps them apart."""
    paged = _paged(project, {"layer": "swc", "element": "ExampleSWC"}, limit=2)["message"]
    filtered = _filtered(project, {"layer": "swc", "element": "ExampleSWC"}, [{"field": "type", "exists": True}])
    assert "`limit`" in paged and "`where`" not in paged
    assert "`where`" in filtered["message"] and "`limit`" not in filtered["message"]


def test_the_three_not_applicable_messages_name_the_shape_they_were_asked_at(project: Any) -> None:  # noqa: F811 - the imported fixture
    """Each refusal names the kind of thing the address named, per shape; swapped nouns would misdirect a client."""
    element = {"layer": "swc", "element": "ExampleSWC"}
    scalar = {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "type"}]}
    collection = {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "ports"}]}

    # `members` is legal at a layer address alone, so all three refuse, each naming a different thing.
    assert "this address names an element" in _sliced_refusal(project, element)
    assert "this address names a single value" in _sliced_refusal(project, scalar)
    assert "this address names one collection already" in _sliced_refusal(project, collection)

    # `where` selects from a set, so the collection answers and the other two refuse with the same nouns.
    where = [{"field": "type", "exists": True}]
    assert "this address names an element" in _filtered(project, element, where)["message"]
    assert "this address names a single value" in _filtered(project, scalar, where)["message"]


def _sliced_refusal(project: Any, address: dict[str, Any]) -> str:  # noqa: F811 - the imported fixture
    answer = handle_request(
        {"operation": "read", "address": address, "members": "ports"},
        project=project,
    )
    assert answer["error"] == "schema-violation", answer
    return answer["message"]


def test_after_without_a_limit_is_refused_before_the_model_is_read(project: Any) -> None:  # noqa: F811 - the imported fixture
    """``dependentRequired``: a page is a bounded window, refused at pass A before the model opens."""
    answer = _paged(project, {"layer": "implementation_types"}, after="float32")
    assert answer["error"] == "schema-violation"
    with pytest.raises(EnvelopeError, match="bounded window"):
        ReadRequest(address=Address(layer="implementation_types"), after="float32")


@pytest.mark.parametrize(
    "limit",
    [0, -1, 3.5, True, "4", None],
    ids=["zero", "negative", "float", "bool", "string", "null"],
)
def test_a_limit_that_is_not_a_page_size_is_refused(project: Any, limit: Any) -> None:  # noqa: F811 - the imported fixture
    """``minimum: 1``, an integer, never an explicit ``null``; ``true`` because ``bool`` is an ``int``."""
    assert _paged(project, {"layer": "implementation_types"}, limit=limit)["error"] == "schema-violation"


# The page against the budget and the chain


def test_the_hint_page_size_is_published_in_the_reads_block(project: Any) -> None:  # noqa: F811 - the imported fixture
    """A client reads the offered page size, read at the call, so what is advertised is what is offered."""
    reads = handle_request({"operation": "discover"}, project=project)["reads"]
    assert reads["hint_page_size"] == HINT_PAGE_SIZE
    assert reads["budget_wire_bytes"] == RESPONSE_BUDGET_WIRE_BYTES


def test_the_join_row_ceiling_is_published_in_the_reads_block(project: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811 - the imported fixture
    """``reads.join.row_ceiling`` is the ceiling the engine holds, read at the call: lowering one lowers both."""
    import swcraft_tools.editing.read as read_module

    reads = handle_request({"operation": "discover"}, project=project)["reads"]
    assert reads["join"]["row_ceiling"] == read_module.JOIN_ROW_CEILING == 50_000
    monkeypatch.setattr(read_module, "JOIN_ROW_CEILING", 7)
    assert handle_request({"operation": "discover"}, project=project)["reads"]["join"]["row_ceiling"] == 7


def _self_join_request(entries: int) -> dict[str, Any]:
    """A ``swc`` layer read joined *entries* times with itself on ``element``, each entry under its own alias."""
    return {
        "operation": "read",
        "address": {"layer": "swc"},
        "form": "index",
        "join": [
            {"with": {"address": {"layer": "swc"}}, "on": [{"left": "element", "right": "element"}], "as": f"s{n}"}
            for n in range(1, entries + 1)
        ],
    }


def test_a_join_of_max_entries_entries_is_answered_and_one_more_is_refused(project: Any) -> None:  # noqa: F811 - the imported fixture
    """``query.JOIN_MAX_ENTRIES`` (8) entries are answered; a ninth is ``schema-violation`` before the model is read."""
    import swcraft_tools.query as query_module

    answered = handle_request(_self_join_request(query_module.JOIN_MAX_ENTRIES), project=project)
    assert answered["response"] == "read", answered
    rows = answered["value"]["identities"]
    assert rows and all(row["s8"]["element"] == row["element"] for row in rows)
    refused = handle_request(_self_join_request(query_module.JOIN_MAX_ENTRIES + 1), project=project)
    assert refused["response"] == "error"
    assert refused["error"] == "schema-violation"
    assert refused["failure_class"] == "invalid"
    assert query_module.join_entries_refusal(9) in refused["message"]


def test_the_join_entry_cap_is_published_in_the_reads_block(project: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811 - the imported fixture
    """``reads.join.max_entries`` is ``query.JOIN_MAX_ENTRIES``, read at the call.

    Lowering it on ``query.request`` lowers what is published and what is refused together.
    """
    import swcraft_tools.query.request as query_request

    reads = handle_request({"operation": "discover"}, project=project)["reads"]
    assert reads["join"] == {"row_ceiling": 50_000, "max_entries": query_request.JOIN_MAX_ENTRIES}
    assert query_request.JOIN_MAX_ENTRIES == 8
    monkeypatch.setattr(query_request, "JOIN_MAX_ENTRIES", 2)
    assert handle_request({"operation": "discover"}, project=project)["reads"]["join"]["max_entries"] == 2
    answer = handle_request(_self_join_request(3), project=project)
    assert answer["error"] == "schema-violation"


def test_a_busted_page_is_refused_with_a_hint_at_the_declared_size(
    wide_model: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page that does not fit is refused and offered :data:`~swcraft_tools.editing.read.HINT_PAGE_SIZE`.

    Never a size found by re-measuring (the costliest refusal would project the address again); the
    hint keeps the address, filter and cursor and changes only the window.
    """
    monkeypatch.setattr("swcraft_tools.editing.read.RESPONSE_BUDGET_WIRE_BYTES", 4_000)
    snapshot = load_snapshot(str(wide_model))
    with pytest.raises(OverBudget) as refused:
        read_value(snapshot, Address(layer="connectors"), form="full", limit=200)

    hints = refused.value.hints
    paged = [hint for hint in hints if hint.limit != 200]
    assert paged, "a served window wider than the declared size is offered the declared size"
    assert [hint.limit for hint in paged] == [HINT_PAGE_SIZE]
    assert paged[-1] is hints[-1], "the page is the chain's last step, below the narrower forms"
    assert [hint.form for hint in hints] == ["summary", "index", "full"]
    assert all(hint.address == Address(layer="connectors") for hint in hints)


def test_a_page_already_at_or_below_the_declared_size_is_not_offered_a_page(
    wide_model: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hint that replays the request is not a step of the chain.

    Judged against what was served, not the requested ``limit``: a window of ten cannot be narrowed to
    fifty (the argument :func:`~swcraft_tools.editing.read.narrower_forms` makes about forms).
    """
    monkeypatch.setattr("swcraft_tools.editing.read.RESPONSE_BUDGET_WIRE_BYTES", 2_000)
    snapshot = load_snapshot(str(wide_model))
    with pytest.raises(OverBudget) as refused:
        read_value(snapshot, Address(layer="connectors"), form="full", limit=10)
    assert refused.value.hints, "the chain is two steps deep on every layer"
    assert all(hint.limit == 10 for hint in refused.value.hints)


def test_an_unpaged_refusal_of_a_one_page_set_is_still_unchanged_by_the_page_key(
    wide_model: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unpaged refusal of a one-page set is offered no page.

    Twenty elements, so ``min(HINT_PAGE_SIZE, total)`` is the whole set and its page is no step; the
    chain is the narrower-form one, which keeps ``negative/read-layer-full-over-budget.json``
    describing the hints a server sends. A longer set is offered its first page
    (``packages/tools/tests/test_editing_budget.py``).
    """
    monkeypatch.setattr("swcraft_tools.editing.read.RESPONSE_BUDGET_WIRE_BYTES", 4_000)
    snapshot = load_snapshot(str(wide_model))
    assert scale_model.WIDE_SWCS <= HINT_PAGE_SIZE, "the premise: this layer is one page or less"
    with pytest.raises(OverBudget) as refused:
        read_value(snapshot, Address(layer="swc"), form="full")
    assert [hint.form for hint in refused.value.hints] == ["summary", "index"]
    assert all(hint.limit is None for hint in refused.value.hints)


def test_a_paged_answer_is_measured_as_the_response_that_carries_it() -> None:
    """The measured thing is the real ``readResponse`` envelope, the ``page`` block inside it."""
    address = Address(layer="implementation_types")
    snapshot = load_snapshot(str(BASIC_MODEL_ROOT))
    answer = read_answer(snapshot, address, form="index", limit=3)
    with_page = measure_response(answer.value, address, "index", page=answer.page)
    assert with_page == measure(
        {
            "response": "read",
            "address": {"layer": "implementation_types"},
            "form": "index",
            "page": {"total": 12, "returned": 3, "truncated": True, "next": "float32"},
            "value": answer.value,
        }
    )
    assert with_page > measure_response(answer.value, address, "index")


# The guarantee under an edit, stated and no more


def test_a_keyset_page_perturbs_only_the_edit_point(tmp_path: Path) -> None:
    """A keyset page perturbs only the edit point, and nothing beyond that is claimed.

    A page is re-read from the files, so a walk crossing an edit is not isolated; a cursor anchored to
    a value makes an element removed before it move ``total`` visibly where an offset would skip one.
    """
    project = vector_project(tmp_path)  # noqa: F811 - shadows the imported fixture
    layer = Path(project.resolved_model_root) / "data_types" / "implementation"
    first = _paged(project, {"layer": "implementation_types"}, form="index", limit=4)
    assert first["value"]["identities"] == ["bool", "boolean", "float32", "float64"]
    assert first["page"]["total"] == 12

    # Removed BEFORE the cursor: every later element's offset moves by one, the cursor does not.
    (layer / "bool.yaml").unlink()
    second = _paged(project, {"layer": "implementation_types"}, form="index", limit=4, after=first["page"]["next"])
    assert second["value"]["identities"] == ["int16", "int32", "int64", "int8"]
    assert second["page"]["total"] == 11, "the set moved, and the answer says so"

    # The cursor element itself removed is a refusal, not a different window.
    (layer / "float64.yaml").unlink()
    refused = _paged(project, {"layer": "implementation_types"}, form="index", limit=4, after=first["page"]["next"])
    assert refused["error"] == "broken-reference"


def test_a_requirement_whose_delivered_busts_the_budget_is_refused_and_never_cut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A large ``delivered`` is measured like any field: refused whole with narrower hints, answered whole above it."""
    model_root = make_empty_model_root(tmp_path)
    delivered = {f"field_{index:03d}": "x" * 300 for index in range(400)}
    requirement = {
        "id": "SR_WIDE",
        "title": "A wide delivery",
        "description": "Every field the tool delivered.",
        "version": 1,
        "source": "external",
        "delivered": delivered,
    }
    target = model_element_path(model_root, "SR_WIDE", layer="requirements")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(requirement), encoding="utf-8", newline="\n")
    snapshot = load_snapshot(str(model_root))
    address = Address(layer="requirements", element="SR_WIDE")

    with pytest.raises(OverBudget) as refused:
        read_value(snapshot, address, form="full")
    assert refused.value.measured.wire_bytes > RESPONSE_BUDGET_WIRE_BYTES
    assert refused.value.hints, "an element with a collection is offered a narrower form"
    assert all(hint.address == address for hint in refused.value.hints)

    monkeypatch.setattr("swcraft_tools.editing.read.RESPONSE_BUDGET_WIRE_BYTES", 100_000_000)
    assert read_value(snapshot, address, form="full")["delivered"] == delivered
