"""``read``'s member slice and path, ``derived``, ``join``, the size refusal and the requirements values."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import editing_vector_fixtures as fixtures
import pytest
import yaml
from editing_read_support import (
    BASIC_MODEL_ROOT,
    FORMS,
    member_slice_read,
    project,  # noqa: F401 - the fixture, found by name
    vector_project,
)
from repo_paths import REPO_ROOT
from repo_scripts import copy_agent_task_bench
from swcraft_tools.editing import registry as reg
from swcraft_tools.editing.address import (
    Address,
    AddressError,
    FieldStep,
)
from swcraft_tools.editing.discovery import discover
from swcraft_tools.editing.engine import handle_request
from swcraft_tools.editing.protocol import (
    EnvelopeError,
    JoinCondition,
    JoinedRead,
    JoinEntry,
    ReadRequest,
    WhereClause,
)
from swcraft_tools.editing.read import (
    HINT_PAGE_SIZE,
    OverBudget,
    ReadClauses,
    ReadMissError,
    measure,
    measure_response,
    read_answer,
    read_value,
)
from swcraft_tools.query import row_cursor_refusal
from swcraft_tools.snapshot import load_snapshot

# The member slice: `members`
#
# "Every port on interface A, with its owner" is a question no address can ask (a path without an
# element is not an address), so the slice is a request key, and the other three keys keep their
# meaning over it. The wide fixture (20 components x 50 ports, all on one interface) tests the
# composition; `examples/basic` keeps the shapes readable.


def test_every_member_of_a_collection_is_answered_with_the_element_that_owns_it(project: Any) -> None:  # noqa: F811 - the imported fixture
    """A row plus the sliced field name is exactly the address of that member."""
    answer = member_slice_read(project, {"layer": "swc"}, "ports")
    assert answer["form"] == "summary", "a slice answers a set, so it takes the set default"
    assert answer["members"] == "ports"
    assert answer["value"] == [
        {
            "element": "ExampleConsumerSWC",
            "member": {
                "name": "rIn",
                "direction": "require",
                "interface": "IExample",
                "measures": 0,
                "com_specs": 0,
                "satisfies": 0,
            },
        },
        {
            "element": "ExampleSWC",
            "member": {
                "name": "pOut",
                "direction": "provide",
                "interface": "IExample",
                "measures": 0,
                "com_specs": 0,
                "satisfies": 0,
            },
        },
    ]


def test_every_port_on_one_interface_with_its_owners_is_one_request(wide_model: Path) -> None:
    """Every port on one interface with its owner is one request on the wide fixture.

    Through the address vocabulary that is twenty reads, each refused at ``full``, and a client-side join.
    """
    snapshot = load_snapshot(str(wide_model))
    on_the_interface = read_value(
        snapshot,
        Address(layer="swc"),
        form="index",
        members="ports",
        where=(WhereClause(field="interface", equals="ISig"),),
    )
    assert on_the_interface["count"] == 20 * 50
    assert {identity["element"] for identity in on_the_interface["identities"]} == {f"S{i}" for i in range(20)}

    # With a second clause, narrow enough for `summary` under the real budget: one port per component.
    rows = read_value(
        snapshot,
        Address(layer="swc"),
        members="ports",
        where=(WhereClause(field="interface", equals="ISig"), WhereClause(field="name", equals="p0")),
    )
    assert len(rows) == 20
    assert {row["element"] for row in rows} == {f"S{index}" for index in range(20)}
    # `interface` is optional, and a set reference stays in the summary whether required or not.
    assert rows[0] == {
        "element": "S0",
        "member": {
            "name": "p0",
            "direction": "provide",
            "interface": "ISig",
            "measures": 0,
            "com_specs": 0,
            "satisfies": 0,
        },
    }


def test_the_filter_selects_members_and_not_their_owners(project: Any) -> None:  # noqa: F811 - the imported fixture
    """``where`` at a slice tests the member: a field only the owning element declares is ``unknown-field``."""
    only_provide = member_slice_read(
        project, {"layer": "swc"}, "ports", where=[{"field": "direction", "equals": "provide"}]
    )
    assert [row["element"] for row in only_provide["value"]] == ["ExampleSWC"]
    assert only_provide["where"] == [{"field": "direction", "equals": "provide"}]

    by_owner_field = member_slice_read(project, {"layer": "swc"}, "ports", where=[{"field": "type", "exists": True}])
    assert by_owner_field["error"] == "unknown-field"
    assert "type" in by_owner_field["message"]
    # The collection's refusal, not the layer's (asserted in full by
    # `test_the_filter_refusal_names_the_vocabulary_the_address_actually_has`).
    assert "member kind of this collection" in by_owner_field["message"]


@pytest.mark.parametrize("form", FORMS)
def test_a_slice_is_published_in_every_form_at_the_collections_own_member_rule(project: Any, form: str) -> None:  # noqa: F811 - the imported fixture
    """One set of rows, three widths, at the collection's own member rule: ``index`` is the row minus the member."""
    answer = member_slice_read(project, {"layer": "swc"}, "ports", form=form)
    assert answer["form"] == form
    if form == "index":
        assert answer["value"] == {
            "count": 2,
            "identities": [
                {"element": "ExampleConsumerSWC", "member": "rIn"},
                {"element": "ExampleSWC", "member": "pOut"},
            ],
        }
    else:
        first = answer["value"][0]["member"]
        assert ("description" in first) == (form == "full")
        assert first["name"] == "rIn"


def test_the_page_windows_the_rows_and_the_cursor_names_one_member_of_one_element(wide_model: Path) -> None:
    """A row identity is the owner and the member: two components may each carry a port ``p0``.

    The cursor is the row minus the member, what the ``index`` form shows.
    """
    snapshot = load_snapshot(str(wide_model))
    first = read_answer(snapshot, Address(layer="swc"), form="index", members="ports", limit=3)
    assert first.value["identities"] == [
        {"element": "S0", "member": "p0"},
        {"element": "S0", "member": "r0"},
        {"element": "S0", "member": "p1"},
    ]
    assert first.page is not None
    assert (first.page.total, first.page.returned, first.page.truncated) == (1000, 3, True)
    assert first.page.next == {"element": "S0", "member": "p1"}

    second = read_answer(snapshot, Address(layer="swc"), form="index", members="ports", limit=2, after=first.page.next)
    assert second.value["identities"] == [{"element": "S0", "member": "r1"}, {"element": "S0", "member": "p2"}]


def test_a_slice_walked_in_pages_reproduces_the_whole_slice(project: Any) -> None:  # noqa: F811 - the imported fixture
    """The window property, at the slice: nothing skipped, nothing repeated."""
    whole = member_slice_read(project, {"layer": "swc"}, "ports", form="index")["value"]["identities"]
    walked: list[Any] = []
    request: dict[str, Any] = {"form": "index", "limit": 1}
    while True:
        answer = member_slice_read(project, {"layer": "swc"}, "ports", **request)
        walked.extend(answer["value"]["identities"])
        assert answer["page"]["total"] == len(whole)
        if "next" not in answer["page"]:
            break
        request = {"form": "index", "limit": 1, "after": answer["page"]["next"]}
    assert walked == whole


def test_a_filtered_paged_summary_slice_composes_in_one_request(wide_model: Path) -> None:
    """``members``, ``where``, the page and ``form`` in one call, ``page.total`` counting the filtered slice."""
    snapshot = load_snapshot(str(wide_model))
    answer = read_answer(
        snapshot,
        Address(layer="swc"),
        form="summary",
        members="ports",
        where=(WhereClause(field="direction", equals="require"),),
        limit=2,
    )
    assert answer.form == "summary"
    assert answer.page is not None
    assert (answer.page.total, answer.page.returned, answer.page.truncated) == (500, 2, True)
    assert answer.value == [
        {
            "element": "S0",
            "member": {
                "name": "r0",
                "direction": "require",
                "interface": "ISig",
                "measures": 0,
                "com_specs": 0,
                "satisfies": 0,
            },
        },
        {
            "element": "S0",
            "member": {
                "name": "r1",
                "direction": "require",
                "interface": "ISig",
                "measures": 0,
                "com_specs": 0,
                "satisfies": 0,
            },
        },
    ]


def test_a_whole_value_collections_members_are_answered_verbatim_with_their_owners(project: Any) -> None:  # noqa: F811 - the imported fixture
    """``memory.accessible``'s plain strings are answered verbatim (``summarize_collection``), each with its memory."""
    answer = member_slice_read(project, {"layer": "hardware"}, "accessible")
    assert answer["value"] == [{"element": "RAM0", "member": "CORE0"}]
    assert answer["form"] == "summary"
    # Its identity IS the member, so the index carries the same value.
    indexed = member_slice_read(project, {"layer": "hardware"}, "accessible", form="index")
    assert indexed["value"] == {"count": 1, "identities": [{"element": "RAM0", "member": "CORE0"}]}


def test_a_map_collection_slices_by_key_and_pages_by_it(tmp_path: Path) -> None:
    """``swc.memory``'s row says ``key``, the word the address uses; the cursor is the row minus the value."""
    project = vector_project(tmp_path)  # noqa: F811 - shadows the imported fixture
    element = Path(project.resolved_model_root) / "swc" / "example" / "ExampleSWC.yaml"
    element.write_text(
        element.read_text(encoding="utf-8").replace("  RAM0: 2048", "  RAM0: 2048\n  ROM0: 512"),
        encoding="utf-8",
        newline="\n",
    )
    answer = member_slice_read(project, {"layer": "swc"}, "memory")
    assert answer["value"] == [
        {"element": "ExampleConsumerSWC", "key": "RAM0", "member": 1536},
        {"element": "ExampleSWC", "key": "RAM0", "member": 2048},
        {"element": "ExampleSWC", "key": "ROM0", "member": 512},
    ]

    paged = member_slice_read(project, {"layer": "swc"}, "memory", limit=2)
    assert paged["page"] == {
        "total": 3,
        "returned": 2,
        "truncated": True,
        "next": {"element": "ExampleSWC", "key": "RAM0"},
    }
    assert member_slice_read(project, {"layer": "swc"}, "memory", limit=2, after=paged["page"]["next"])["value"] == [
        {"element": "ExampleSWC", "key": "ROM0", "member": 512}
    ]


def test_the_response_echoes_the_slice_only_when_there_was_one(project: Any) -> None:  # noqa: F811 - the imported fixture
    """Nothing in a row names the collection it came from; the echo does."""
    assert member_slice_read(project, {"layer": "swc"}, "ports")["members"] == "ports"
    assert "members" not in handle_request({"operation": "read", "address": {"layer": "swc"}}, project=project)


def test_a_kind_that_does_not_declare_the_collection_is_a_selection_and_not_an_error(project: Any) -> None:  # noqa: F811 - the imported fixture
    """A kind that does not declare the collection is a selection, not an error.

    ``elements`` is declared by ``implementation_record`` alone, which ``examples/basic`` holds none of,
    so the answer is the empty slice.
    """
    answer = member_slice_read(project, {"layer": "implementation_types"}, "elements")
    assert answer["value"] == []
    assert answer["members"] == "elements"


# The slice refusals


def test_an_undeclared_collection_name_is_unknown_field(project: Any) -> None:  # noqa: F811 - the imported fixture
    answer = member_slice_read(project, {"layer": "swc"}, "connections")
    assert answer["error"] == "unknown-field"
    assert answer["failure_class"] == "invalid"
    assert "connections" in answer["message"]
    # The address is the one the client sent: `members` is not a path step.
    assert answer["addresses"] == [{"layer": "swc"}]


def test_a_declared_field_that_is_not_a_collection_is_schema_violation(project: Any) -> None:  # noqa: F811 - the imported fixture
    """``members`` on a scalar is refused, the message pointing at ``where``, the key that answers it."""
    answer = member_slice_read(project, {"layer": "swc"}, "type")
    assert answer["error"] == "schema-violation"
    assert "`where`" in answer["message"], "the message says which key answers it instead"
    assert answer["addresses"] == [{"layer": "swc"}]


@pytest.mark.parametrize(
    ("address", "shape"),
    [
        ({"layer": "swc", "element": "ExampleSWC"}, "element"),
        ({"layer": "swc", "element": "ExampleSWC", "path": [{"field": "type"}]}, "scalar field"),
        ({"layer": "swc", "element": "ExampleSWC", "path": [{"field": "ports"}]}, "collection"),
        ({"layer": "swc", "element": "ExampleSWC", "path": [{"field": "ports"}, {"member": "pOut"}]}, "member"),
        ({"layer": "swc", "element": "ExampleSWC", "path": [{"field": "memory"}, {"key": "RAM0"}]}, "map entry"),
    ],
    ids=("element", "scalar-field", "collection", "member", "map-entry"),
)
def test_a_slice_at_anything_but_a_layer_address_is_schema_violation(
    project: Any,  # noqa: F811 - the imported fixture
    address: dict[str, Any],
    shape: str,
) -> None:
    """A slice is asked of a layer only; a collection address already answers one element's members."""
    answer = member_slice_read(project, address, "ports")
    assert answer["error"] == "schema-violation", shape
    assert "`members`" in answer["message"]
    assert answer["addresses"] == [address]


def test_a_slice_refusal_names_the_slice_and_not_the_filter_or_the_page(project: Any) -> None:  # noqa: F811 - the imported fixture
    """Slice, filter and page refusals share a code and keep three messages apart."""
    sliced = member_slice_read(project, {"layer": "swc", "element": "ExampleSWC"}, "ports")["message"]
    assert "`members`" in sliced and "`where`" not in sliced and "`limit`" not in sliced


# The slice against the form, the budget and the chain


def test_a_sliced_answer_is_measured_as_the_response_that_carries_it() -> None:
    """The envelope is the measured thing, and the slice echo is inside it."""
    address = Address(layer="swc")
    snapshot = load_snapshot(str(BASIC_MODEL_ROOT))
    value = read_value(snapshot, address, members="ports")
    with_echo = measure_response(value, address, "summary", clauses=ReadClauses(members="ports"))
    assert with_echo == measure(
        {
            "response": "read",
            "address": {"layer": "swc"},
            "form": "summary",
            "members": "ports",
            "value": value,
        }
    )
    assert with_echo > measure_response(value, address, "summary")


def test_every_hint_of_a_sliced_refusal_replays_the_same_slice(
    wide_model: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hint changes the width and nothing else: dropping ``members`` would ask for the elements."""
    monkeypatch.setattr("swcraft_tools.editing.read.RESPONSE_BUDGET_WIRE_BYTES", 20_000)
    snapshot = load_snapshot(str(wide_model))
    where = (WhereClause(field="direction", equals="provide"),)
    with pytest.raises(OverBudget) as refused:
        read_value(snapshot, Address(layer="swc"), form="full", members="ports", where=where)

    hints = refused.value.hints
    assert [hint.form for hint in hints] == ["summary", "index", "full"], (
        "the collection's own chain, then the paged step at the form that was served"
    )
    assert [hint.limit for hint in hints] == [None, None, HINT_PAGE_SIZE]
    assert all(hint.members == "ports" for hint in hints)
    assert all(hint.where == where for hint in hints)
    assert all(hint.address == Address(layer="swc") for hint in hints)


def test_a_slice_answers_in_pages_where_no_form_of_it_fits(wide_model: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A thousand ports fit in no width; the same slice with a page does, ``total`` saying what is left."""
    monkeypatch.setattr("swcraft_tools.editing.read.RESPONSE_BUDGET_WIRE_BYTES", 20_000)
    snapshot = load_snapshot(str(wide_model))
    for form in FORMS:
        with pytest.raises(OverBudget):
            read_value(snapshot, Address(layer="swc"), form=form, members="ports")

    answer = read_answer(snapshot, Address(layer="swc"), form="summary", members="ports", limit=HINT_PAGE_SIZE)
    assert answer.page is not None
    assert (answer.page.total, answer.page.returned) == (1000, HINT_PAGE_SIZE)


def test_a_slice_leaves_the_layers_own_read_untouched(project: Any) -> None:  # noqa: F811 - the imported fixture
    """The key is opt-in: a read that names none answers exactly what it did."""
    plain = handle_request({"operation": "read", "address": {"layer": "swc"}}, project=project)
    assert [element["name"] for element in plain["value"]] == ["ExampleConsumerSWC", "ExampleSWC"]
    assert "members" not in plain and "page" not in plain and "where" not in plain


# What the mechanism does not reach, measured


#: The same-named collections two top-level kinds of a layer declare. An external interface stub's
#: member-name lists against the interface kinds' members: ``slice_members`` takes the first
#: declaration and skips the stub's, of another shape. ``satisfies`` on the interface and hardware
#: kinds has one shape, so no element is skipped.
SHARED_COLLECTION_NAMES = {
    ("interfaces", "operations"): ("client_server", "external_interface"),
    ("interfaces", "data_elements"): ("sender_receiver", "external_interface"),
    ("interfaces", "satisfies"): ("sender_receiver", "client_server", "external_interface"),
    ("hardware", "satisfies"): ("processor", "core", "memory", "partition"),
}

#: The pairs above whose declarations share one shape, so the stated limit skips nothing.
SAME_SHAPE_SHARED_NAMES = {("interfaces", "satisfies"), ("hardware", "satisfies")}

#: Every path step past the first at which two kinds declare one collection name; the data-received
#: and timing events' ``disabled_modes`` have one shape, so the slice skips neither.
STEP_SHARED_COLLECTION_NAMES = {
    **SHARED_COLLECTION_NAMES,
    ("swc", "runnables.events.disabled_modes"): ("timing_event", "data_event"),
}


@pytest.mark.parametrize("layer_name", reg.REGISTRY.layer_names)
def test_no_declared_layer_declares_one_collection_name_in_two_top_level_kinds(layer_name: str) -> None:
    """No declared layer declares one collection name in two top-level kinds.

    The stated limit of ``slice_members``: the first declaring kind's collection decides, and an element whose kind
    declares the name with another shape is skipped. Any pair beyond :data:`SHARED_COLLECTION_NAMES` fails here.
    """
    seen: dict[str, list[str]] = {}
    for kind in reg.REGISTRY.layer(layer_name).top_level_kinds:
        for field in kind.fields:
            if field.collection is None:
                continue
            seen.setdefault(field.name, []).append(kind.kind)
    shared = {(layer_name, name): tuple(kinds) for name, kinds in seen.items() if len(kinds) > 1}
    expected = {key: kinds for key, kinds in SHARED_COLLECTION_NAMES.items() if key[0] == layer_name}
    assert shared == expected, (
        f"{sorted(set(shared) ^ set(expected))}: read `slice_members`' stated limit before deciding which "
        "declaration a slice takes"
    )


@pytest.mark.parametrize(("layer_name", "name"), sorted(SAME_SHAPE_SHARED_NAMES))
def test_a_same_shape_shared_name_declares_one_identity_rule(layer_name: str, name: str) -> None:
    """Every kind sharing ``satisfies`` declares the same collection, so none is skipped."""
    declarations = {
        (field.collection.member_identity, field.collection.member_kinds, field.collection.identity_field)
        for kind in reg.REGISTRY.layer(layer_name).top_level_kinds
        for field in kind.fields
        if field.name == name and field.collection is not None
    }
    assert len(declarations) == 1, declarations


def test_a_slice_of_satisfies_answers_every_kind_that_declares_it() -> None:
    """``impact_model`` links one element of each hardware and interface kind, and each answers."""
    snapshot = load_snapshot(
        str(REPO_ROOT / "packages" / "tools" / "tests" / "fixtures" / "recorded_oracles" / "impact_model")
    )
    hardware = read_answer(snapshot, Address(layer="hardware"), form="full", members="satisfies").value
    interfaces = read_answer(snapshot, Address(layer="interfaces"), form="full", members="satisfies").value
    assert [row["element"] for row in hardware] == ["CPU", "CORE0", "RAM0", "PARTITION0"]
    assert [row["element"] for row in interfaces] == ["ISpeed", "IDiagnostics"]
    assert {row["member"] for row in [*hardware, *interfaces]} == {"REQ_SPEED_001@1"}


def test_a_slice_of_a_shared_collection_name_skips_the_stub_s_list(tmp_path: Path) -> None:
    """An interface stub's listed operation names are no row of the slice."""
    project = fixtures.build_fixture(tmp_path / "project", "read-swc-element")  # noqa: F811 - shadows the imported fixture
    interfaces = project / "model" / "interfaces"
    (interfaces / "IStubbed.yaml").write_text(
        "name: IStubbed\nkind: external_interface\nexternal_ref: /Ext/IStubbed\n"
        "external_dest: CLIENT-SERVER-INTERFACE\noperations:\n- Get\n",
        encoding="utf-8",
        newline="\n",
    )
    snapshot = load_snapshot(str(project / "model"))
    rows = read_answer(snapshot, Address(layer="interfaces"), form="full", members="operations").value
    assert rows and {row["element"] for row in rows} == {"IDiagnosticService"}, rows
    stub = read_value(snapshot, Address(layer="interfaces", element="IStubbed", path=(FieldStep("operations"),)))
    assert stub == ["Get"]


def test_a_slice_where_only_a_stub_lists_the_name_is_empty_and_no_refusal(tmp_path: Path) -> None:
    """A stub's listed names give an empty slice, neither refusal nor names: they are read at the element's address."""
    project = fixtures.build_fixture(tmp_path / "project", "read-swc-element")  # noqa: F811 - shadows the imported fixture
    interfaces = project / "model" / "interfaces"
    (interfaces / "IDiagnosticService.yaml").unlink()
    (interfaces / "IStubbed.yaml").write_text(
        "name: IStubbed\nkind: external_interface\nexternal_ref: /Ext/IStubbed\n"
        "external_dest: CLIENT-SERVER-INTERFACE\noperations:\n- Get\n",
        encoding="utf-8",
        newline="\n",
    )
    snapshot = load_snapshot(str(project / "model"))

    assert read_answer(snapshot, Address(layer="interfaces"), form="full", members="operations").value == []


@pytest.mark.parametrize("layer_name", reg.REGISTRY.layer_names)
def test_no_declared_layer_declares_one_name_as_a_collection_and_as_a_scalar(layer_name: str) -> None:
    """The slice's second stated limit: no layer declares one name as a collection and as a scalar.

    A sibling's string would spread one character to a row, a number raise a bare ``TypeError``.
    ``slice_members`` and ``query.slicing._member_rows`` skip what an element's own kind does not
    declare as a collection, so this measures the shipped contract; a new pair would silently change
    which elements a slice answers for.
    """
    collections: dict[str, str] = {}
    scalars: dict[str, str] = {}
    for kind in reg.REGISTRY.layer(layer_name).top_level_kinds:
        for field in kind.fields:
            (collections if field.collection is not None else scalars)[field.name] = kind.kind
    clashing = sorted(set(collections) & set(scalars))
    assert clashing == [], (
        f"in layer '{layer_name}' the name(s) {clashing} are a collection on one top-level kind and a "
        "single value on another; read `slice_members`' stated limits before changing what a slice skips"
    )


# The member path: a dotted `members`
#
# `members: "runnables.writes"` is every member of a collection nested under another, each row
# carrying its owner chain as `through`. The seed is the shipped vector's: the base's
# sender-receiver traffic as runnable accesses.

#: The vector whose seed every test of this section reads.
PATH_SEED = "read-swc-members-path-runnable-writes"


@pytest.fixture
def path_project(tmp_path: Path) -> Any:
    return vector_project(tmp_path, PATH_SEED)


def yaml_load(path: Path) -> Any:
    """One seeded element file, read for a test to edit."""
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def yaml_dump(document: Any) -> str:
    return yaml.safe_dump(document, default_flow_style=False, sort_keys=False)


def test_a_path_answers_every_write_of_every_runnable_with_its_owner_chain(path_project: Any) -> None:
    """The row is ``{element, through, member}`` in every form, ``through`` naming the runnable."""
    indexed = member_slice_read(path_project, {"layer": "swc"}, "runnables.writes", form="index")
    assert indexed["members"] == "runnables.writes"
    assert indexed["value"] == {
        "count": 3,
        "identities": [
            {"element": "ExampleSWC", "through": ["ExampleRun"], "member": {"port": "pOut", "element": "value"}},
            {"element": "ExampleSWC", "through": ["ExampleRun"], "member": {"port": "pPhysical", "element": "speed"}},
            {
                "element": "ExampleSWC",
                "through": ["ExampleSlowRun"],
                "member": {"port": "pPhysical", "element": "speed"},
            },
        ],
    }
    reads = member_slice_read(path_project, {"layer": "swc"}, "runnables.reads", form="index")["value"]
    assert reads == {
        "count": 2,
        "identities": [
            {
                "element": "ExampleConsumerSWC",
                "through": ["ExampleConsumerRun"],
                "member": {"port": "rIn", "element": "value"},
            },
            {
                "element": "ExampleConsumerSWC",
                "through": ["ExampleConsumerRun"],
                "member": {"port": "rPhysical", "element": "speed"},
            },
        ],
    }


@pytest.mark.parametrize("form", ["summary", "full"])
def test_a_path_carries_through_at_summary_and_full_too(path_project: Any, form: str) -> None:
    """``through`` is how to address the member, so every width publishes it, before the member."""
    rows = member_slice_read(path_project, {"layer": "swc"}, "runnables.writes", form=form)["value"]
    assert [(row["element"], row["through"]) for row in rows] == [
        ("ExampleSWC", ["ExampleRun"]),
        ("ExampleSWC", ["ExampleRun"]),
        ("ExampleSWC", ["ExampleSlowRun"]),
    ]
    assert all(list(row) == ["element", "through", "member"] for row in rows)
    assert all(row["member"]["port"] and row["member"]["element"] for row in rows)
    assert ("name" in rows[0]["member"]) == (form == "full"), "the unset stated name is a `full`-only field"


def test_the_filter_at_a_path_selects_the_final_member(path_project: Any) -> None:
    """``where`` tests the member at the END of the path, in its own kind's vocabulary."""
    answer = member_slice_read(
        path_project,
        {"layer": "swc"},
        "runnables.writes",
        form="index",
        where=[{"field": "port", "equals": "pPhysical"}],
    )
    assert [row["through"] for row in answer["value"]["identities"]] == [["ExampleRun"], ["ExampleSlowRun"]]
    # A field only the intermediate member declares is not in that vocabulary.
    refused = member_slice_read(
        path_project, {"layer": "swc"}, "runnables.writes", where=[{"field": "min_start_interval", "exists": True}]
    )
    assert refused["error"] == "unknown-field"


def test_a_page_continues_past_a_cursor_that_carries_through(path_project: Any) -> None:
    """Two runnables write one ``(port, element)`` pair, so the cursor needs ``through`` to name one row."""
    first = member_slice_read(path_project, {"layer": "swc"}, "runnables.writes", form="index", limit=2)
    cursor = first["page"]["next"]
    assert cursor == {
        "element": "ExampleSWC",
        "through": ["ExampleRun"],
        "member": {"port": "pPhysical", "element": "speed"},
    }
    second = member_slice_read(path_project, {"layer": "swc"}, "runnables.writes", form="index", limit=2, after=cursor)
    assert second["value"]["identities"] == [
        {"element": "ExampleSWC", "through": ["ExampleSlowRun"], "member": {"port": "pPhysical", "element": "speed"}}
    ]
    assert "next" not in second["page"]

    # And walked one row at a time it reproduces the whole slice: nothing skipped, nothing repeated.
    whole = member_slice_read(path_project, {"layer": "swc"}, "runnables.writes", form="index")["value"]["identities"]
    walked: list[Any] = []
    request: dict[str, Any] = {"form": "index", "limit": 1}
    while True:
        answer = member_slice_read(path_project, {"layer": "swc"}, "runnables.writes", **request)
        walked.extend(answer["value"]["identities"])
        if "next" not in answer["page"]:
            break
        request = {"form": "index", "limit": 1, "after": answer["page"]["next"]}
    assert walked == whole

    # A cursor whose chain names a runnable that writes nothing of the kind is not a row.
    stale = dict(cursor, through=["NoSuchRun"])
    refused = member_slice_read(path_project, {"layer": "swc"}, "runnables.writes", form="index", limit=1, after=stale)
    assert refused["error"] == "broken-reference"


def test_the_two_events_disabled_modes_declare_one_shape() -> None:
    """The one shared name past a first step is one collection, so neither kind is skipped."""
    declarations = {
        (field.collection.member_identity, field.collection.member_kinds, field.collection.identity_field)
        for kind in (reg.REGISTRY.kinds["timing_event"], reg.REGISTRY.kinds["data_event"])
        for field in kind.fields
        if field.name == "disabled_modes" and field.collection is not None
    }
    assert len(declarations) == 1, declarations


def test_a_three_step_path_reaches_a_collection_only_one_member_kind_declares(tmp_path: Path) -> None:
    """``runnables.events.disabled_modes`` reaches a collection only some event kinds declare.

    The intermediate event is a ``whole_value`` member, so its identity in the chain is the event,
    reduced by its collection's rule.
    """
    project = vector_project(tmp_path, PATH_SEED)  # noqa: F811 - shadows the imported fixture
    component = Path(project.resolved_model_root) / "swc" / "example" / "ExampleSWC.yaml"
    document = yaml_load(component)
    document["runnables"][0]["events"] = [
        {
            "type": "timing",
            "period": 0.01,
            "disabled_modes": [{"port": "mMode", "mode_group_ref": "/Modes/Group", "mode_ref": "/Modes/Group/OFF"}],
        },
        {"type": "init"},
    ]
    document["ports"].append({"name": "mMode", "direction": "require", "interface": "IExample"})
    component.write_text(yaml_dump(document), encoding="utf-8", newline="\n")
    snapshot = load_snapshot(str(project.resolved_model_root))
    rows = read_value(snapshot, Address(layer="swc"), form="index", members="runnables.events.disabled_modes")
    assert rows["count"] == 1
    (row,) = rows["identities"]
    mode = {"port": "mMode", "mode_group_ref": "/Modes/Group", "mode_ref": "/Modes/Group/OFF"}
    # The whole-value event in the chain is reduced: no `name: null`, its declared default.
    assert row == {
        "element": "ExampleSWC",
        "through": ["ExampleRun", {"type": "timing", "period": 0.01, "disabled_modes": [mode]}],
        "member": mode,
    }


def _with_two_events(project: Any) -> None:  # noqa: F811 - the imported fixture
    """The provider's first runnable carries a timing event (with ``period``) and an init event (without)."""
    component = Path(project.resolved_model_root) / "swc" / "example" / "ExampleSWC.yaml"
    document = yaml_load(component)
    document["runnables"][0]["events"] = [{"type": "timing", "period": 0.01}, {"type": "init"}]
    component.write_text(yaml_dump(document), encoding="utf-8", newline="\n")


@pytest.mark.parametrize(
    ("clause", "types"),
    [
        ({"field": "period", "equals": 0.01}, ["timing", "timing"]),
        ({"field": "period", "exists": True}, ["timing", "timing", "timing"]),
        ({"field": "period", "exists": False}, ["init"]),
    ],
    ids=("period-equals", "period-exists", "period-absent"),
)
def test_a_filter_at_a_path_ending_at_several_member_kinds_selects(
    path_project: Any, clause: dict[str, Any], types: list[str]
) -> None:
    """``period`` is declared by the timing event and not the init event: a selection, never a refusal."""
    _with_two_events(path_project)
    answer = member_slice_read(path_project, {"layer": "swc"}, "runnables.events", form="index", where=[clause])
    assert [row["member"]["type"] for row in answer["value"]["identities"]] == types, answer


def test_a_map_ending_path_pages_with_a_cursor_carrying_through_and_key(path_project: Any) -> None:
    """``ports.measures``: rows ``{element, through, key}``, and a cursor naming both continues past one."""
    component = Path(path_project.resolved_model_root) / "swc" / "example" / "ExampleConsumerSWC.yaml"
    document = yaml_load(component)
    document["ports"][0]["measures"] = {"value": "e2e", "other": "crc"}
    component.write_text(yaml_dump(document), encoding="utf-8", newline="\n")
    first = member_slice_read(path_project, {"layer": "swc"}, "ports.measures", form="index", limit=1)
    cursor = first["page"]["next"]
    assert cursor == {"element": "ExampleConsumerSWC", "through": ["rIn"], "key": "value"}
    second = member_slice_read(path_project, {"layer": "swc"}, "ports.measures", form="index", limit=1, after=cursor)
    assert second["value"]["identities"] == [{"element": "ExampleConsumerSWC", "through": ["rIn"], "key": "other"}]
    assert "next" not in second["page"]
    full = member_slice_read(path_project, {"layer": "swc"}, "ports.measures", form="full")["value"]
    assert full == [
        {"element": "ExampleConsumerSWC", "through": ["rIn"], "key": "value", "member": "e2e"},
        {"element": "ExampleConsumerSWC", "through": ["rIn"], "key": "other", "member": "crc"},
    ]


def test_rows_of_one_component_type_are_answered_once_however_often_it_is_placed(path_project: Any) -> None:
    """Rows are per component **type**: a row names the element that declares the members, never a placement."""
    model_root = Path(path_project.resolved_model_root)
    group = model_root / "compositions" / "ConsumerGroup.yaml"
    document = yaml_load(group)
    document["members"].append({"name": "SecondProvider", "type": "ExampleSWC"})
    group.write_text(yaml_dump(document), encoding="utf-8", newline="\n")
    assert member_slice_read(path_project, {"layer": "swc"}, "runnables.writes", form="index")["value"]["count"] == 3


# The refusals at a path


@pytest.mark.parametrize(
    ("members", "code", "says"),
    [
        ("runnables.writez", "unknown-field", "'writez'"),
        ("ports.nope", "unknown-field", "'nope'"),
        ("runnables.name", "schema-violation", "every step of a member path names a collection"),
        ("memory.anything", "schema-violation", "a map may only be the last step"),
        ("accessible.anything", "unknown-field", "'accessible'"),
    ],
    ids=("undeclared-second-step", "undeclared-under-ports", "scalar-step", "map-mid-path", "undeclared-first-step"),
)
def test_each_path_refusal_has_its_code_and_names_its_step(
    path_project: Any, members: str, code: str, says: str
) -> None:
    answer = member_slice_read(path_project, {"layer": "swc"}, members)
    assert answer["error"] == code, answer
    assert says in answer["message"]
    assert answer["addresses"] == [{"layer": "swc"}]


def test_a_map_is_refused_mid_path_before_its_next_step_is_resolved(project: Any) -> None:  # noqa: F811 - the imported fixture
    """``memory`` is a map, so a step below it is refused by name, whatever that step is."""
    answer = member_slice_read(project, {"layer": "swc"}, "memory.writes")
    assert answer["error"] == "schema-violation"
    assert "'memory' is a map collection" in answer["message"]


def test_a_path_at_anything_but_a_layer_address_is_schema_violation(path_project: Any) -> None:
    answer = member_slice_read(path_project, {"layer": "swc", "element": "ExampleSWC"}, "runnables.writes")
    assert answer["error"] == "schema-violation"
    assert "`members`" in answer["message"]


@pytest.mark.parametrize("members", [".", ".ports", "ports.", "runnables..writes"])
def test_an_empty_step_is_refused_by_the_envelope(project: Any, members: str) -> None:  # noqa: F811 - the imported fixture
    """An empty step is refused by the envelope as ``schema-violation``."""
    answer = member_slice_read(project, {"layer": "swc"}, members)
    assert answer["error"] == "schema-violation", answer


@pytest.mark.parametrize("members", ["connections", "foo-bar", "runnables.connections"])
def test_an_undeclared_name_stays_unknown_field(project: Any, members: str) -> None:  # noqa: F811 - the imported fixture
    """An undeclared one-step name, a name with no dot that is merely odd, and an undeclared dotted one."""
    answer = member_slice_read(project, {"layer": "swc"}, members)
    assert answer["error"] == "unknown-field", answer
    assert answer["addresses"] == [{"layer": "swc"}]


# The one-step slice is unchanged


def _one_step_collections(layer: reg.LayerDescriptor) -> list[str]:
    names: list[str] = []
    for kind in layer.top_level_kinds:
        for field in kind.fields:
            if field.collection is not None and field.name not in names:
                names.append(field.name)
    return names


@pytest.mark.parametrize("vector", ["read-swc-element", PATH_SEED])
def test_a_one_step_slice_answers_what_each_elements_collection_address_answers(tmp_path: Path, vector: str) -> None:
    """Byte for byte, every shipped collection of every layer at every form, against an oracle the slice skips.

    The oracle reads each element's own collection address at the same form (never
    :func:`slice_members`) and prefixes each identity or member with its owner; a map entry adds its
    ``key``. No one-step row carries ``through``.
    """
    project = vector_project(tmp_path, vector)  # noqa: F811 - shadows the imported fixture
    snapshot = load_snapshot(str(project.resolved_model_root))
    compared = 0
    for layer in reg.REGISTRY.layers:
        order = read_value(snapshot, Address(layer=layer.name), form="index")["identities"]
        for name in _one_step_collections(layer):
            expected: list[dict[str, Any]] = []
            for element in order:
                try:
                    own = read_value(
                        snapshot, Address(layer=layer.name, element=element, path=(FieldStep(name),)), form="index"
                    )
                except (ReadMissError, AddressError):
                    continue
                is_map = any(
                    kind.get_field(name) is not None and kind.get_field(name).collection.kind == "map"  # type: ignore[union-attr]
                    for kind in layer.top_level_kinds
                )
                expected.extend({"element": element, ("key" if is_map else "member"): i} for i in own["identities"])
            sliced = read_value(snapshot, Address(layer=layer.name), form="index", members=name)
            assert sliced == {"count": len(expected), "identities": expected}, (layer.name, name)
            for form in ("summary", "full"):
                published: list[dict[str, Any]] = []
                for element in order:
                    try:
                        own = read_value(
                            snapshot, Address(layer=layer.name, element=element, path=(FieldStep(name),)), form=form
                        )
                    except (ReadMissError, AddressError):
                        continue
                    if isinstance(own, Mapping):
                        published.extend({"element": element, "key": key, "member": item} for key, item in own.items())
                    else:
                        published.extend({"element": element, "member": item} for item in own)
                rows = read_value(snapshot, Address(layer=layer.name), form=form, members=name)
                assert rows == published, (layer.name, name, form)
                assert all("through" not in row for row in rows), (layer.name, name, form)
            compared += 1
    assert compared > 10


def test_a_legacy_slice_keeps_its_duplicate_identities(tmp_path: Path) -> None:
    """Duplicate identities of a ``whole_value`` multiset (two equal timing events) stay two rows."""
    project = vector_project(tmp_path, PATH_SEED)  # noqa: F811 - shadows the imported fixture
    component = Path(project.resolved_model_root) / "swc" / "example" / "ExampleSWC.yaml"
    document = yaml_load(component)
    document["runnables"][1]["events"] = [{"type": "timing", "period": 0.1}, {"type": "timing", "period": 0.1}]
    component.write_text(yaml_dump(document), encoding="utf-8", newline="\n")
    snapshot = load_snapshot(str(project.resolved_model_root))

    events = read_value(snapshot, Address(layer="swc"), form="index", members="runnables.events")
    slow = [row for row in events["identities"] if row["through"] == ["ExampleSlowRun"]]
    assert len(slow) == 2 and slow[0] == slow[1]
    one_step = read_value(snapshot, Address(layer="swc"), form="summary", members="runnables")
    assert [row["member"]["events"] for row in one_step if row["element"] == "ExampleSWC"] == [1, 2]


# The "only pair" gate, at every step


def _step_kind_sets(layer: reg.LayerDescriptor) -> list[tuple[str, tuple[reg.ElementKindDescriptor, ...]]]:
    """Return every set of kinds a path step resolves against, from the live registry.

    Each collection name follows its first declaration, as :func:`slice_members` does.
    """
    found: list[tuple[str, tuple[reg.ElementKindDescriptor, ...]]] = []
    pending: list[tuple[str, tuple[reg.ElementKindDescriptor, ...]]] = [("", layer.top_level_kinds)]
    while pending:
        prefix, kinds = pending.pop(0)
        found.append((prefix, kinds))
        chosen: dict[str, reg.FieldDescriptor] = {}
        for kind in kinds:
            for field in kind.fields:
                if field.collection is not None and field.name not in chosen:
                    chosen[field.name] = field
        for name, field in chosen.items():
            assert field.collection is not None
            members = tuple(reg.REGISTRY.kinds[k] for k in field.collection.member_kinds if k in reg.REGISTRY.kinds)
            if members and field.collection.kind != "map":
                pending.append((f"{prefix}{name}.", members))
    return found


@pytest.mark.parametrize("layer_name", reg.REGISTRY.layer_names)
def test_no_path_step_declares_one_collection_name_in_two_kinds_but_the_known_pair(layer_name: str) -> None:
    """The first stated limit of ``slice_members``, at every step a path can take, not only the first."""
    shared: dict[tuple[str, str], tuple[str, ...]] = {}
    clashing: list[str] = []
    for prefix, kinds in _step_kind_sets(reg.REGISTRY.layer(layer_name)):
        collections: dict[str, list[str]] = {}
        scalars: set[str] = set()
        for kind in kinds:
            for field in kind.fields:
                if field.collection is not None:
                    collections.setdefault(field.name, []).append(kind.kind)
                else:
                    scalars.add(field.name)
        shared |= {
            (layer_name, f"{prefix}{name}"): tuple(owners) for name, owners in collections.items() if len(owners) > 1
        }
        clashing.extend(f"{prefix}{name}" for name in sorted(set(collections) & scalars))
    expected = {key: kinds for key, kinds in STEP_SHARED_COLLECTION_NAMES.items() if key[0] == layer_name}
    assert shared == expected, (
        f"{sorted(set(shared) ^ set(expected))}: read `slice_members`' stated limit before deciding which "
        "declaration a path step takes"
    )
    assert clashing == [], f"{clashing}: a collection on one kind and a single value on another at one path step"


# Computed values: `derived` and the identity rows
#
# A read carrying `derived` answers identity rows at an explicit `form: "index"`: each identity as
# `{"element": ...}`, its computed values under `"derived"`, identical rows collapsed, the page cursor
# the whole row. The seed is the member path's.


def _rows(project: Any, address: dict[str, Any], derived: list[str], **extra: Any) -> dict[str, Any]:  # noqa: F811 - the imported fixture
    """One identity-row read through the engine seam, as a client sends it."""
    return handle_request(
        {"operation": "read", "address": address, "form": "index", "derived": derived} | extra, project=project
    )


#: The seed's two connectors, each resolved through the group's delegation.
SEED_CONNECTION_ROWS = [
    {
        "element": "Example_to_Consumer",
        "derived": {
            "connection_ends": {
                "provider": {"swc": "ExampleSWC", "port": "pOut"},
                "requester": {"swc": "ExampleConsumerSWC", "port": "rIn"},
            }
        },
    },
    {
        "element": "Physical_to_Consumer",
        "derived": {
            "connection_ends": {
                "provider": {"swc": "ExampleSWC", "port": "pPhysical"},
                "requester": {"swc": "ExampleConsumerSWC", "port": "rPhysical"},
            }
        },
    },
]


def test_connection_ends_are_answered_through_the_delegations(path_project: Any) -> None:
    answer = _rows(path_project, {"layer": "connectors"}, ["connection_ends"])
    assert answer["response"] == "read", answer
    assert answer["form"] == "index"
    assert answer["derived"] == ["connection_ends"]
    assert answer["value"] == {"count": 2, "identities": SEED_CONNECTION_ROWS}


def test_base_type_is_answered_on_each_access_through_its_mapping(path_project: Any) -> None:
    """An implementation-typed element and an application-typed one paired by the component's set."""
    answer = _rows(path_project, {"layer": "swc"}, ["base_type"], members="runnables.reads")
    assert answer["response"] == "read", answer
    rows = answer["value"]["identities"]
    assert [row["member"] for row in rows] == [
        {"port": "rIn", "element": "value"},
        {"port": "rPhysical", "element": "speed"},
    ]
    assert {row["derived"]["base_type"]["implementation"] for row in rows} == {"float32"}
    assert all(row["through"] == ["ExampleConsumerRun"] for row in rows)
    assert list(rows[0]) == ["element", "through", "member", "derived"]


def test_effective_level_is_answered_once_per_component(path_project: Any) -> None:
    """The seed allocates no level, so both components are ``QM`` (the vector shows a declared and a derived one)."""
    answer = _rows(path_project, {"layer": "swc"}, ["effective_level"])
    assert answer["response"] == "read", answer
    assert answer["value"]["identities"] == [
        {"element": "ExampleConsumerSWC", "derived": {"effective_level": {"level": "QM", "rating": "QM"}}},
        {"element": "ExampleSWC", "derived": {"effective_level": {"level": "QM", "rating": "QM"}}},
    ]


def test_partitions_answers_each_placed_component_and_no_row_for_the_unplaced(path_project: Any) -> None:
    """The seed runs the consumer in ``PARTITION0`` and the provider in no task: one row (the vector shows two)."""
    answer = _rows(path_project, {"layer": "swc"}, ["partitions"])
    assert answer["response"] == "read", answer
    assert answer["value"]["identities"] == [
        {"element": "ExampleConsumerSWC", "derived": {"partitions": {"partition": "PARTITION0", "core": "CORE0"}}},
    ]


def test_crossing_ends_answers_nothing_where_an_end_runs_in_no_partition(path_project: Any) -> None:
    """The provider runs in no task, so the seed's connectors cross nothing: an empty answer, never a refusal."""
    answer = _rows(path_project, {"layer": "connectors"}, ["crossing_ends"])
    assert answer["response"] == "read", answer
    assert answer["value"] == {"count": 0, "identities": []}


def test_effective_level_and_partitions_are_answered_together(path_project: Any) -> None:
    """The two names share the components: the product of their values, and no row without a partition."""
    answer = _rows(path_project, {"layer": "swc"}, ["effective_level", "partitions"])
    assert answer["response"] == "read", answer
    assert answer["value"]["identities"] == [
        {
            "element": "ExampleConsumerSWC",
            "derived": {
                "effective_level": {"level": "QM", "rating": "QM"},
                "partitions": {"partition": "PARTITION0", "core": "CORE0"},
            },
        },
    ]


def test_a_derived_read_applies_where_before_the_values(path_project: Any) -> None:
    answer = _rows(
        path_project,
        {"layer": "swc"},
        ["base_type"],
        members="runnables.writes",
        where=[{"field": "port", "equals": "pPhysical"}],
    )
    assert answer["where"] == [{"field": "port", "equals": "pPhysical"}]
    assert [row["through"] for row in answer["value"]["identities"]] == [["ExampleRun"], ["ExampleSlowRun"]]


def _fan_out(project: Any) -> None:  # noqa: F811 - the imported fixture
    """Delegate the group's `rIn` twice: one connector reaches two requester ends, `connection_ends` lists it twice."""
    root = Path(project.resolved_model_root)
    consumer = yaml_load(root / "swc" / "example" / "ExampleConsumerSWC.yaml")
    second = {**consumer, "name": "SecondConsumerSWC"}
    (root / "swc" / "example" / "SecondConsumerSWC.yaml").write_text(yaml_dump(second), encoding="utf-8")
    group = yaml_load(root / "compositions" / "ConsumerGroup.yaml")
    group["members"].append({"name": "SecondConsumerSWC", "type": "SecondConsumerSWC"})
    group["delegations"].append(
        {"name": "rIn_to_second", "port": "rIn", "member": "SecondConsumerSWC", "member_port": "rIn"}
    )
    (root / "compositions" / "ConsumerGroup.yaml").write_text(yaml_dump(group), encoding="utf-8")


def test_a_set_valued_name_multiplies_rows_and_a_whole_row_cursor_pages_each_once(path_project: Any) -> None:
    _fan_out(path_project)
    whole = _rows(path_project, {"layer": "connectors"}, ["connection_ends"])["value"]["identities"]
    assert len(whole) == 3
    assert [row["element"] for row in whole] == ["Example_to_Consumer", "Example_to_Consumer", "Physical_to_Consumer"]
    walked: list[Any] = []
    after: Any = None
    while True:
        page = _rows(
            path_project,
            {"layer": "connectors"},
            ["connection_ends"],
            limit=1,
            **({} if after is None else {"after": after}),
        )
        assert page["response"] == "read", page
        walked.extend(page["value"]["identities"])
        assert page["page"]["total"] == 3
        if "next" not in page["page"]:
            break
        after = page["page"]["next"]
        assert after == walked[-1], "the cursor is the whole row, derived included"
    assert walked == whole


def test_an_invalid_models_identical_rows_collapse_to_one(path_project: Any) -> None:
    """Two delegations of one boundary port to one inner port reach the same end twice."""
    root = Path(path_project.resolved_model_root)
    group = yaml_load(root / "compositions" / "ConsumerGroup.yaml")
    group["delegations"].append(
        {"name": "rIn_to_consumer_again", "port": "rIn", "member": "ExampleConsumerSWC", "member_port": "rIn"}
    )
    (root / "compositions" / "ConsumerGroup.yaml").write_text(yaml_dump(group), encoding="utf-8")
    answer = _rows(path_project, {"layer": "connectors"}, ["connection_ends"])
    assert answer["value"] == {"count": 2, "identities": SEED_CONNECTION_ROWS}


def test_a_cursor_the_rows_do_not_carry_is_broken_reference(path_project: Any) -> None:
    stale = {**SEED_CONNECTION_ROWS[0], "derived": {"connection_ends": None}}
    answer = _rows(path_project, {"layer": "connectors"}, ["connection_ends"], limit=1, after=stale)
    assert answer["error"] == "broken-reference", answer


@pytest.mark.parametrize(
    ("address", "derived", "extra", "code"),
    [
        ({"layer": "swc"}, ["no_such_value"], {"members": "runnables.writes"}, "unknown-field"),
        ({"layer": "swc"}, ["connection_ends"], {}, "schema-violation"),
        ({"layer": "swc"}, ["base_type"], {}, "schema-violation"),
        ({"layer": "swc"}, ["base_type"], {"members": "ports"}, "schema-violation"),
        ({"layer": "connectors"}, ["base_type"], {}, "schema-violation"),
        ({"layer": "connectors"}, ["effective_level"], {}, "schema-violation"),
        ({"layer": "swc"}, ["effective_level"], {"members": "runnables.reads"}, "schema-violation"),
        ({"layer": "connectors"}, ["partitions"], {}, "schema-violation"),
        ({"layer": "swc"}, ["crossing_ends"], {}, "schema-violation"),
    ],
    ids=[
        "outside-the-vocabulary",
        "ends-at-swc",
        "base-type-at-components",
        "base-type-at-ports",
        "base-type-at-connectors",
        "effective-level-at-connectors",
        "effective-level-at-a-member-path",
        "partitions-at-connectors",
        "crossing-ends-at-components",
    ],
)
def test_a_derived_name_outside_its_at_is_refused_never_blank(
    path_project: Any, address: dict[str, Any], derived: list[str], extra: dict[str, Any], code: str
) -> None:
    answer = _rows(path_project, address, derived, **extra)
    assert answer["response"] == "error", answer
    assert answer["error"] == code
    assert answer["addresses"] == [address]
    assert "`derived`" in answer["message"]


def test_the_members_refusal_comes_before_the_derived_one(path_project: Any) -> None:
    """Members, then where, then derived: a misspelt path is told about first."""
    answer = _rows(path_project, {"layer": "swc"}, ["no_such_value"], members="runnables.writez")
    assert answer["error"] == "unknown-field"
    assert "writez" in answer["message"]


@pytest.mark.parametrize(
    "body",
    [
        {"address": {"layer": "swc", "element": "ExampleSWC"}, "form": "index", "derived": ["base_type"]},
        {"address": {"layer": "connectors"}, "derived": ["connection_ends"]},
        {"address": {"layer": "connectors"}, "form": "summary", "derived": ["connection_ends"]},
    ],
    ids=["element-address", "no-form", "summary-form"],
)
def test_the_envelope_refuses_derived_off_a_layer_or_without_index(path_project: Any, body: dict[str, Any]) -> None:
    answer = handle_request({"operation": "read", **body}, project=path_project)
    assert answer["error"] == "schema-violation", answer


def test_a_derived_read_over_the_budget_is_offered_a_page_that_replays(
    path_project: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Page hints only, each carrying `form` and `derived`; the hint is a request the server answers."""
    import swcraft_tools.editing.read as read_module

    _fan_out(path_project)
    answered = _rows(path_project, {"layer": "connectors"}, ["connection_ends"])
    budget = measure(answered) - 1
    monkeypatch.setattr(read_module, "RESPONSE_BUDGET_WIRE_BYTES", budget)
    monkeypatch.setattr(read_module, "HINT_PAGE_SIZE", 1)
    refused = _rows(path_project, {"layer": "connectors"}, ["connection_ends"])
    assert refused["error"] == "over-budget", refused
    assert refused["measured"]["elements"] == 3
    hints = refused["hints"]
    assert hints == [
        {
            "operation": "read",
            "address": {"layer": "connectors"},
            "form": "index",
            "limit": 1,
            "derived": ["connection_ends"],
        }
    ]
    replayed = handle_request(hints[0], project=path_project)
    assert replayed["response"] == "read", replayed
    assert replayed["value"]["identities"] == answered["value"]["identities"][:1]


def test_one_row_over_the_budget_is_refused_with_no_hint(path_project: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Today's eligibility rule is kept: no page is offered at or below `HINT_PAGE_SIZE` rows."""
    import swcraft_tools.editing.read as read_module

    monkeypatch.setattr(read_module, "RESPONSE_BUDGET_WIRE_BYTES", 10)
    refused = _rows(path_project, {"layer": "connectors"}, ["connection_ends"], limit=1)
    assert refused["error"] == "over-budget", refused
    assert "hints" not in refused


def test_the_reads_block_publishes_the_validators_vocabulary(path_project: Any) -> None:
    from swcraft_tools.validator import DERIVED

    reads = discover(path_project)["reads"]
    assert reads["derived"] == [entry.as_json() for entry in DERIVED]
    assert [entry["name"] for entry in reads["derived"]] == [
        "connection_ends",
        "base_type",
        "effective_level",
        "partitions",
        "crossing_ends",
        "unconnected",
        "core",
        "realised_by",
        "allocation",
        "stale_links",
    ]


def test_every_published_at_is_declared_by_the_live_registry() -> None:
    """The ``at`` of each published entry names a declared layer and, where given, a declared collection path."""
    from swcraft_tools.validator import DERIVED

    for entry in DERIVED:
        layer = reg.REGISTRY.layer(entry.at["layer"])
        for path in entry.at.get("members", []):
            kinds = layer.top_level_kinds
            for step in path.split("."):
                fields = [field for field in (kind.get_field(step) for kind in kinds) if field is not None]
                assert fields and fields[0].collection is not None, (entry.name, path, step)
                kinds = tuple(reg.REGISTRY.element_kind(name) for name in fields[0].collection.member_kinds)


# The join: inner, on equal values at statically checked row paths
#
# An outer row is kept once per joined row whose `right` values equal its `left` values, the match
# nested under `as`. Every path is checked against the declared row shape first; the nested reads
# are answered unmeasured, and only the joined answer meets the budget.

#: The sender-receiver connection table request, as its vector ships it.
PILOT_JOIN_REQUEST: dict[str, Any] = fixtures.load_vectors()["read-swc-writes-joined-to-readers"]["input"]

#: One entry: each write joined to the connector whose provider end it is.
WRITES_TO_CONNECTORS: dict[str, Any] = {
    "with": {"address": {"layer": "connectors"}, "derived": ["connection_ends"]},
    "on": [
        {"left": "element", "right": "derived.connection_ends.provider.swc"},
        {"left": "member.port", "right": "derived.connection_ends.provider.port"},
    ],
    "as": "connection",
}


def _joined_read(project: Any, join: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:  # noqa: F811 - the imported fixture
    """The writes of every runnable, joined by *join*, through the engine seam."""
    body = {"operation": "read", "address": {"layer": "swc"}, "form": "index", "members": "runnables.writes"}
    return handle_request(body | {"join": join} | extra, project=project)


def _table(answer: Mapping[str, Any]) -> list[tuple[Any, ...]]:
    """The joined rows as (writer runnable, port, connector, reader component, reader runnable)."""
    return [
        (
            row["through"][0],
            row["member"]["port"],
            row["connection"]["element"],
            row["reader"]["element"],
            row["reader"]["through"][0],
        )
        for row in answer["value"]["identities"]
    ]


def test_a_one_entry_join_nests_each_match_under_its_alias(path_project: Any) -> None:
    answer = _joined_read(path_project, [WRITES_TO_CONNECTORS])
    assert answer["response"] == "read", answer
    assert answer["join"] == [WRITES_TO_CONNECTORS]
    rows = answer["value"]["identities"]
    assert [(row["through"], row["member"]["port"], row["connection"]["element"]) for row in rows] == [
        (["ExampleRun"], "pOut", "Example_to_Consumer"),
        (["ExampleRun"], "pPhysical", "Physical_to_Consumer"),
        (["ExampleSlowRun"], "pPhysical", "Physical_to_Consumer"),
    ]
    assert list(rows[0]) == ["element", "through", "member", "connection"]
    assert rows[0]["connection"] == SEED_CONNECTION_ROWS[0]


def test_the_two_entry_pilot_request_answers_the_sender_receiver_table(path_project: Any) -> None:
    answer = handle_request(PILOT_JOIN_REQUEST, project=path_project)
    assert answer["response"] == "read", answer
    assert _table(answer) == [
        ("ExampleRun", "pOut", "Example_to_Consumer", "ExampleConsumerSWC", "ExampleConsumerRun"),
        ("ExampleRun", "pPhysical", "Physical_to_Consumer", "ExampleConsumerSWC", "ExampleConsumerRun"),
        ("ExampleSlowRun", "pPhysical", "Physical_to_Consumer", "ExampleConsumerSWC", "ExampleConsumerRun"),
    ]
    assert {row["derived"]["base_type"]["implementation"] for row in answer["value"]["identities"]} == {"float32"}


def test_a_fan_out_multiplies_rows_and_a_non_match_is_dropped(path_project: Any) -> None:
    _fan_out(path_project)
    answer = handle_request(PILOT_JOIN_REQUEST, project=path_project)
    assert _table(answer) == [
        ("ExampleRun", "pOut", "Example_to_Consumer", "ExampleConsumerSWC", "ExampleConsumerRun"),
        ("ExampleRun", "pOut", "Example_to_Consumer", "SecondConsumerSWC", "ExampleConsumerRun"),
        ("ExampleRun", "pPhysical", "Physical_to_Consumer", "ExampleConsumerSWC", "ExampleConsumerRun"),
        ("ExampleSlowRun", "pPhysical", "Physical_to_Consumer", "ExampleConsumerSWC", "ExampleConsumerRun"),
    ]
    only_physical = {
        **WRITES_TO_CONNECTORS,
        "with": {**WRITES_TO_CONNECTORS["with"], "where": [{"field": "name", "equals": "Physical_to_Consumer"}]},
    }
    narrowed = _joined_read(path_project, [only_physical])
    assert [row["member"]["port"] for row in narrowed["value"]["identities"]] == ["pPhysical", "pPhysical"]


def test_a_page_replay_of_a_joined_answer_yields_every_row_once(path_project: Any) -> None:
    _fan_out(path_project)
    whole = handle_request(PILOT_JOIN_REQUEST, project=path_project)["value"]["identities"]
    walked: list[Any] = []
    after: Any = None
    while True:
        page = handle_request(
            PILOT_JOIN_REQUEST | {"limit": 1} | ({} if after is None else {"after": after}), project=path_project
        )
        assert page["response"] == "read", page
        walked.extend(page["value"]["identities"])
        if "next" not in page["page"]:
            break
        after = page["page"]["next"]
        assert after == walked[-1], "the cursor is the whole row, every alias included"
    assert walked == whole
    assert len(walked) == 4


@pytest.mark.parametrize(
    "address",
    [
        {"layer": "swc", "element": "ExampleSWC"},
        {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "runnables"}]},
        {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "ports"}, {"member": "pOut"}]},
    ],
    ids=["element", "field", "member"],
)
def test_join_at_a_non_layer_address_is_refused(path_project: Any, address: dict[str, Any]) -> None:
    body = {"operation": "read", "address": address, "form": "index", "join": [WRITES_TO_CONNECTORS]}
    answer = handle_request(body, project=path_project)
    assert answer["error"] == "schema-violation", answer


def test_a_bad_path_is_refused_on_an_empty_model(path_project: Any) -> None:
    """Decided from the declarations: a model with no component and no connector is refused all the same."""
    root = Path(path_project.resolved_model_root)
    for layer in ("swc", "connectors"):
        for path in (root / layer).rglob("*.yaml"):
            path.unlink()
    good = _joined_read(path_project, [WRITES_TO_CONNECTORS])
    assert good["value"] == {"count": 0, "identities": []}, good
    bad = {**WRITES_TO_CONNECTORS, "on": [{"left": "member", "right": "derived.connection_ends.provider.port"}]}
    answer = _joined_read(path_project, [bad])
    assert answer["error"] == "schema-violation", answer
    assert answer["addresses"] == [{"layer": "swc"}]
    assert "join 'connection': `left` path 'member'" in answer["message"]
    assert "'member.port'" in answer["message"], "the refusal lists the values the row does declare"


@pytest.mark.parametrize(
    ("joined", "code"),
    [
        ({"address": {"layer": "connectors"}, "derived": ["base_type"]}, "schema-violation"),
        ({"address": {"layer": "connectors"}, "derived": ["nope"]}, "unknown-field"),
        ({"address": {"layer": "connectors"}, "members": "nope"}, "unknown-field"),
        ({"address": {"layer": "connectors"}, "where": [{"field": "nope", "equals": 1}]}, "unknown-field"),
        ({"address": {"layer": "no_such_layer"}}, "unknown-field"),
        ({"address": {"layer": "swc"}, "where": [{"field": "nope", "equals": 1}]}, "unknown-field"),
        ({"address": {"layer": "swc"}, "members": "runnables.nope"}, "unknown-field"),
        ({"address": {"layer": "swc"}, "members": "name"}, "schema-violation"),
        ({"address": {"layer": "swc"}, "where": [{"field": "ports", "exists": True}]}, "schema-violation"),
    ],
    ids=[
        "derived-at-another-set",
        "derived-unknown",
        "members-unknown",
        "where-unknown",
        "layer-undeclared",
        "same-layer-where-unknown",
        "same-layer-members-unknown",
        "same-layer-members-not-a-collection",
        "same-layer-where-at-a-collection",
    ],
)
def test_a_joined_reads_own_refusal_carries_its_address_and_names_its_alias(
    path_project: Any, joined: dict[str, Any], code: str
) -> None:
    """A joined read's refusal has the type, code and address the read would earn alone.

    The message names the entry, since the ``swc`` address alone cannot tell which of the two reads it was about.
    """
    entry = {"with": joined, "on": [{"left": "element", "right": "element"}], "as": "connection"}
    answer = _joined_read(path_project, [entry])
    assert answer["error"] == code, answer
    assert answer["addresses"] == [joined["address"]]
    assert answer["message"].startswith("join 'connection': "), answer


def test_a_join_on_a_through_step_tells_two_rows_apart_by_their_runnable(path_project: Any) -> None:
    """``through.0`` is read off the row's owner chain: two writes of one port match only their own runnable's task."""
    root = Path(path_project.resolved_model_root)
    task = yaml_load(root / "tasks" / "Task_10ms.yaml")
    task["runnables"].append({"swc": "ExampleSWC", "runnable": "ExampleSlowRun"})
    (root / "tasks" / "Task_10ms.yaml").write_text(yaml_dump(task), encoding="utf-8")
    entry = {
        "with": {"address": {"layer": "tasks"}, "members": "runnables"},
        "on": [{"left": "element", "right": "member.swc"}, {"left": "through.0", "right": "member.runnable"}],
        "as": "task",
    }
    answer = _joined_read(path_project, [entry])
    assert answer["value"]["identities"] == [
        {
            "element": "ExampleSWC",
            "through": ["ExampleSlowRun"],
            "member": {"port": "pPhysical", "element": "speed"},
            "task": {
                "element": "Task_10ms",
                "member": {"swc": "ExampleSWC", "instance": None, "runnable": "ExampleSlowRun"},
            },
        }
    ], answer


def test_a_join_on_a_map_key_and_on_a_whole_value_member(path_project: Any) -> None:
    """A map-ending path's row carries ``key``, a whole-value member's ``member``; each joins on its own leaf."""

    def self_join(members: str, path: str) -> list[tuple[str, str]]:
        body = {
            "operation": "read",
            "address": {"layer": "swc"},
            "form": "index",
            "members": members,
            "join": [
                {
                    "with": {"address": {"layer": "swc"}, "members": members},
                    "on": [{"left": path, "right": path}],
                    "as": "peer",
                }
            ],
        }
        answer = handle_request(body, project=path_project)
        assert answer["response"] == "read", answer
        return [(row["element"], row["peer"]["element"]) for row in answer["value"]["identities"]]

    root = Path(path_project.resolved_model_root)
    consumer = yaml_load(root / "swc" / "example" / "ExampleConsumerSWC.yaml")
    consumer["memory"] = {"ROM0": 512}
    (root / "swc" / "example" / "ExampleConsumerSWC.yaml").write_text(yaml_dump(consumer), encoding="utf-8")
    assert self_join("memory", "key") == [("ExampleConsumerSWC", "ExampleConsumerSWC"), ("ExampleSWC", "ExampleSWC")]
    assert self_join("data_type_mappings", "member") == [
        ("ExampleConsumerSWC", "ExampleConsumerSWC"),
        ("ExampleConsumerSWC", "ExampleSWC"),
        ("ExampleSWC", "ExampleConsumerSWC"),
        ("ExampleSWC", "ExampleSWC"),
    ]


def test_a_stale_cursor_on_a_joined_answer_is_broken_reference(path_project: Any) -> None:
    first = _joined_read(path_project, [WRITES_TO_CONNECTORS], limit=1)
    stale = {**first["page"]["next"], "connection": {"element": "Removed_Connector"}}
    answer = _joined_read(path_project, [WRITES_TO_CONNECTORS], limit=1, after=stale)
    assert answer["error"] == "broken-reference", answer
    # One sentence for both surfaces: `swcraft query --request` differs only in rendering the cursor.
    assert answer["message"] == row_cursor_refusal(json.dumps(stale, ensure_ascii=False)), answer


def test_a_direct_caller_is_held_to_the_envelopes_rows_rule(path_project: Any) -> None:
    """``read_value`` is an entry point of its own: ``derived`` without ``form: "index"`` is refused."""
    snapshot = load_snapshot(str(path_project.resolved_model_root))
    with pytest.raises(EnvelopeError, match='states `form: "index"`'):
        read_value(snapshot, Address(layer="connectors"), form="full", derived=["connection_ends"])
    with pytest.raises(EnvelopeError, match="a read carrying `derived`"):
        read_value(snapshot, Address(layer="swc", element="ExampleSWC"), form="index", derived=["base_type"])


def _self_join_entries(entries: int) -> tuple[JoinEntry, ...]:
    """*entries* Python-built ``swc`` self-joins on ``element``, each under its own alias."""
    return tuple(
        JoinEntry(
            read=JoinedRead(address=Address(layer="swc")),
            on=(JoinCondition(left="element", right="element"),),
            alias=f"s{n}",
        )
        for n in range(1, entries + 1)
    )


def test_a_python_built_request_is_held_to_the_join_entry_cap() -> None:
    """The cap is the construction path's, not the JSON parser's alone: nine Python-built entries are refused."""
    import swcraft_tools.query as query_module

    admitted = ReadRequest(Address(layer="swc"), form="index", join=_self_join_entries(query_module.JOIN_MAX_ENTRIES))
    assert len(admitted.join) == query_module.JOIN_MAX_ENTRIES
    with pytest.raises(EnvelopeError) as refusal:
        ReadRequest(Address(layer="swc"), form="index", join=_self_join_entries(query_module.JOIN_MAX_ENTRIES + 1))
    assert str(refusal.value) == query_module.join_entries_refusal(9)


def test_a_direct_read_answer_caller_is_held_to_the_join_entry_cap(path_project: Any) -> None:
    """``read_answer`` is an entry point of its own: a ninth join entry is refused with the one sentence."""
    import swcraft_tools.query as query_module

    snapshot = load_snapshot(str(path_project.resolved_model_root))
    with pytest.raises(EnvelopeError) as refusal:
        read_answer(
            snapshot,
            Address(layer="swc"),
            form="index",
            join=_self_join_entries(query_module.JOIN_MAX_ENTRIES + 1),
        )
    assert str(refusal.value) == query_module.join_entries_refusal(9)


def test_prefix_sharing_aliases_both_answer(path_project: Any) -> None:
    second = {**WRITES_TO_CONNECTORS, "as": "connection2"}
    answer = _joined_read(path_project, [WRITES_TO_CONNECTORS, second])
    rows = answer["value"]["identities"]
    assert rows and all(row["connection"] == row["connection2"] for row in rows)


def test_a_join_at_the_ceiling_is_admitted_and_one_row_over_is_refused_with_its_exact_weight(
    path_project: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ceiling counts rows exactly: at it the answer is unchanged, one under it the entry is refused.

    ``elements`` is the row count and ``wire_bytes`` (from the buckets) the unpaged answer's size.
    """
    import swcraft_tools.editing.read as read_module

    _fan_out(path_project)
    [first, _second] = PILOT_JOIN_REQUEST["join"]
    request = PILOT_JOIN_REQUEST | {"join": [first]}
    answered = handle_request(request, project=path_project)
    assert answered["response"] == "read", answered
    rows = len(answered["value"]["identities"])
    monkeypatch.setattr(read_module, "JOIN_ROW_CEILING", rows)
    assert handle_request(request, project=path_project) == answered, "a product at the ceiling is admitted"
    monkeypatch.setattr(read_module, "JOIN_ROW_CEILING", rows - 1)
    refused = handle_request(request, project=path_project)
    assert refused["error"] == "over-budget", refused
    assert refused["measured"] == {
        "wire_bytes": measure(answered),
        "budget": read_module.RESPONSE_BUDGET_WIRE_BYTES,
        "elements": rows,
    }
    assert "hints" not in refused
    assert f"join row ceiling of {rows - 1}" in refused["message"]


def test_a_join_over_the_ceiling_is_refused_before_it_is_built_with_no_hint(
    path_project: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refused whatever ``limit`` it carries: every page builds the whole join, so a page narrows nothing."""
    import swcraft_tools.editing.read as read_module

    _fan_out(path_project)
    whole = handle_request(PILOT_JOIN_REQUEST, project=path_project)
    rows = whole["value"]["identities"]
    monkeypatch.setattr(read_module, "JOIN_ROW_CEILING", len(rows) - 1)
    monkeypatch.setattr(read_module, "HINT_PAGE_SIZE", 1)
    for request in (
        PILOT_JOIN_REQUEST,
        PILOT_JOIN_REQUEST | {"limit": 1},
        PILOT_JOIN_REQUEST | {"limit": 3, "after": rows[0]},
    ):
        refused = handle_request(request, project=path_project)
        assert refused["error"] == "over-budget", refused
        assert refused["failure_class"] == "invalid"
        assert refused["addresses"] == [{"layer": "swc"}]
        assert refused["measured"]["elements"] > len(rows) - 1
        assert refused["measured"]["budget"] == read_module.RESPONSE_BUDGET_WIRE_BYTES
        assert "hints" not in refused, "no page hint and no `where` hint: neither is a sound step"
        assert "every page builds the whole join" in refused["message"]
        assert "with `where`" in refused["message"]


def test_a_refused_join_narrowed_with_where_answers(path_project: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A `where` on the joined read brings the join under the ceiling, which holds both entries' rows summed."""
    import swcraft_tools.editing.read as read_module

    _fan_out(path_project)
    [first, second] = PILOT_JOIN_REQUEST["join"]
    whole = handle_request(PILOT_JOIN_REQUEST, project=path_project)
    rows = whole["value"]["identities"]
    built = len(handle_request(PILOT_JOIN_REQUEST | {"join": [first]}, project=path_project)["value"]["identities"])
    narrowed_first = {
        **first,
        "with": {**first["with"], "where": [{"field": "name", "equals": "Physical_to_Consumer"}]},
    }
    narrowed_request = PILOT_JOIN_REQUEST | {"join": [narrowed_first, second]}
    narrowed_built = len(
        handle_request(PILOT_JOIN_REQUEST | {"join": [narrowed_first]}, project=path_project)["value"]["identities"]
    ) + len(handle_request(narrowed_request, project=path_project)["value"]["identities"])
    ceiling = built + len(rows) - 1
    assert narrowed_built <= ceiling
    monkeypatch.setattr(read_module, "JOIN_ROW_CEILING", ceiling)
    assert handle_request(PILOT_JOIN_REQUEST, project=path_project)["error"] == "over-budget"
    narrowed = handle_request(narrowed_request, project=path_project)
    assert narrowed["response"] == "read", narrowed
    assert narrowed["value"]["identities"] == [
        row for row in rows if row["connection"]["element"] == "Physical_to_Consumer"
    ]


def test_an_earlier_entry_is_refused_on_the_rows_it_would_build(
    path_project: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Entry by entry: an entry over the ceiling is refused before a later one could drop its rows."""
    import swcraft_tools.editing.read as read_module

    _fan_out(path_project)
    [first, _second] = PILOT_JOIN_REQUEST["join"]
    alone = handle_request(PILOT_JOIN_REQUEST | {"join": [first]}, project=path_project)
    assert alone["response"] == "read", alone
    dropping = {
        "with": {"address": {"layer": "swc"}, "where": [{"field": "name", "equals": "NoSuchSWC"}]},
        "on": [{"left": "element", "right": "element"}],
        "as": "nobody",
    }
    request = PILOT_JOIN_REQUEST | {"join": [first, dropping]}
    assert handle_request(request, project=path_project)["value"] == {"count": 0, "identities": []}
    monkeypatch.setattr(read_module, "JOIN_ROW_CEILING", len(alone["value"]["identities"]) - 1)
    refused = handle_request(request, project=path_project)
    assert refused["error"] == "over-budget", refused
    assert refused["measured"]["elements"] == len(alone["value"]["identities"])
    assert f"by entry '{first['as']}'" in refused["message"]


def test_the_ceiling_bounds_the_whole_join_summed_over_its_entries(
    path_project: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cumulative, not per entry: every entry under the ceiling, their sum over it, is refused.

    A per-entry ceiling would admit up to ``query.JOIN_MAX_ENTRIES`` entries just under it. At a
    ceiling one under the two entries' sum, the second is refused before it builds a row; ``elements``
    is the sum and ``wire_bytes`` the refused entry's unpaged answer.
    """
    import swcraft_tools.editing.read as read_module

    _fan_out(path_project)
    [first, second] = PILOT_JOIN_REQUEST["join"]
    alone = handle_request(PILOT_JOIN_REQUEST | {"join": [first]}, project=path_project)
    whole = handle_request(PILOT_JOIN_REQUEST, project=path_project)
    assert alone["response"] == whole["response"] == "read", (alone, whole)
    built_first = len(alone["value"]["identities"])
    built_second = len(whole["value"]["identities"])
    total = built_first + built_second
    assert 0 < built_first < total and 0 < built_second < total
    monkeypatch.setattr(read_module, "JOIN_ROW_CEILING", total)
    assert handle_request(PILOT_JOIN_REQUEST, project=path_project) == whole, "the sum exactly at the ceiling"
    monkeypatch.setattr(read_module, "JOIN_ROW_CEILING", total - 1)
    assert handle_request(PILOT_JOIN_REQUEST | {"join": [first]}, project=path_project) == alone
    refused = handle_request(PILOT_JOIN_REQUEST, project=path_project)
    assert refused["error"] == "over-budget", refused
    assert refused["measured"] == {
        "wire_bytes": measure(whole),
        "budget": read_module.RESPONSE_BUDGET_WIRE_BYTES,
        "elements": total,
    }
    assert "hints" not in refused
    assert (
        f"would build {total} row(s) in total by entry '{second['as']}' ({built_second} of them" in (refused["message"])
    )
    assert f"join row ceiling of {total - 1} rows for the whole join" in refused["message"]


def test_a_join_under_the_ceiling_whose_answer_busts_is_offered_a_page_that_replays_and_no_form(
    path_project: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under the ceiling a join is a set like any other: over the budget it is offered the page alone."""
    import swcraft_tools.editing.read as read_module

    answered = handle_request(PILOT_JOIN_REQUEST, project=path_project)
    monkeypatch.setattr(read_module, "RESPONSE_BUDGET_WIRE_BYTES", measure(answered) - 1)
    monkeypatch.setattr(read_module, "HINT_PAGE_SIZE", 1)
    refused = handle_request(PILOT_JOIN_REQUEST, project=path_project)
    assert refused["error"] == "over-budget", refused
    assert refused["measured"]["elements"] == len(answered["value"]["identities"]) == 3
    expected_hint = PILOT_JOIN_REQUEST | {"limit": 1}
    assert refused["hints"] == [expected_hint], "the page alone: no narrower form under `join`"
    replayed = handle_request(refused["hints"][0], project=path_project)
    assert replayed["response"] == "read", replayed
    assert replayed["value"]["identities"] == answered["value"]["identities"][:1]


def test_a_joined_page_over_the_budget_is_offered_a_page_carrying_its_after_verbatim(
    path_project: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A walk that busts continues from where it stopped: the hint keeps the request's whole-row cursor."""
    import swcraft_tools.editing.read as read_module

    _fan_out(path_project)
    whole = handle_request(PILOT_JOIN_REQUEST, project=path_project)["value"]["identities"]
    request = PILOT_JOIN_REQUEST | {"limit": 3, "after": whole[0]}
    answered = handle_request(request, project=path_project)
    monkeypatch.setattr(read_module, "RESPONSE_BUDGET_WIRE_BYTES", measure(answered) - 1)
    monkeypatch.setattr(read_module, "HINT_PAGE_SIZE", 1)
    refused = handle_request(request, project=path_project)
    assert refused["error"] == "over-budget", refused
    assert refused["hints"] == [request | {"limit": 1}]
    replayed = handle_request(refused["hints"][0], project=path_project)
    assert replayed["value"]["identities"] == [whole[1]]


def test_one_joined_row_over_the_budget_is_refused_with_no_hint(
    path_project: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import swcraft_tools.editing.read as read_module

    monkeypatch.setattr(read_module, "RESPONSE_BUDGET_WIRE_BYTES", 10)
    refused = handle_request(PILOT_JOIN_REQUEST | {"limit": 1}, project=path_project)
    assert refused["error"] == "over-budget", refused
    assert "hints" not in refused


def test_a_nested_read_over_the_budget_is_not_refused(path_project: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the joined answer is measured: a nested read the budget would refuse on its own is answered inside it."""
    import swcraft_tools.editing.read as read_module

    root = Path(path_project.resolved_model_root)
    for number in range(60):
        (root / "connectors" / f"Spare_{number:02d}.yaml").write_text(
            yaml_dump(
                {
                    "name": f"Spare_{number:02d}",
                    "from": {"swc": "ExampleSWC", "port": "pOut"},
                    "to": {"swc": "ExampleConsumerSWC", "port": "rIn"},
                }
            ),
            encoding="utf-8",
        )
    body = {
        "operation": "read",
        "address": {"layer": "connectors"},
        "form": "index",
        "where": [{"field": "name", "equals": "Example_to_Consumer"}],
        "join": [
            {
                "with": {"address": {"layer": "connectors"}},
                "on": [{"left": "element", "right": "element"}],
                "as": "same",
            }
        ],
    }
    answered = handle_request(body, project=path_project)
    assert answered["value"] == {
        "count": 1,
        "identities": [{"element": "Example_to_Consumer", "same": {"element": "Example_to_Consumer"}}],
    }
    monkeypatch.setattr(read_module, "RESPONSE_BUDGET_WIRE_BYTES", measure(answered))
    assert handle_request(body, project=path_project) == answered
    nested_alone = handle_request(
        {"operation": "read", "address": {"layer": "connectors"}, "form": "index"}, project=path_project
    )
    assert nested_alone["error"] == "over-budget", "the nested read alone busts, so the case is not vacuous"


# A size refusal names the CLI where the CLI can answer
#
# `swcraft query --request` answers a layer address in `index` (with or without `members`, `derived`
# or `join`) or `full` form, so the sentence is carried by those refusals (paged and join-ceiling;
# `full` in test_read_names_the_cli_at_full.py) and by no `summary`, below-layer or `discover`
# refusal. The hints are unchanged.

#: A layer read the CLI answers, without and with each of the row keys.
_CLI_SHAPED_REQUESTS: dict[str, dict[str, Any]] = {
    "plain index": {"operation": "read", "address": {"layer": "swc"}, "form": "index"},
    "members": {"operation": "read", "address": {"layer": "swc"}, "form": "index", "members": "runnables.writes"},
    "derived and join": PILOT_JOIN_REQUEST,
    "where over derived": {
        "operation": "read",
        "address": {"layer": "swc"},
        "form": "index",
        "derived": ["effective_level"],
        "where": [{"field": "derived.effective_level.rating", "equals": "QM"}],
    },
}


def _cli_answer(body: dict[str, Any], project: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any):  # noqa: F811 - the imported fixture
    """*body* minus `operation`, written to a file and answered as JSON by the command the sentence names.

    The argv is read off :data:`CLI_ANSWERS_SENTENCE`, so a sentence naming a command that cannot
    answer (one omitting the required `--project`) fails here.
    """
    import shlex

    from swcraft_tools.cli import main
    from swcraft_tools.editing.read import CLI_ANSWERS_SENTENCE

    request = tmp_path / "cli-request.json"
    request.write_text(
        json.dumps({key: value for key, value in body.items() if key != "operation"}), encoding="utf-8", newline="\n"
    )
    manifest = str(Path(project.resolved_project_root) / "swcraft.yaml")
    written = shlex.split(CLI_ANSWERS_SENTENCE.split("`")[1])
    assert written[:2] == ["swcraft", "query"] and "FILE" in written and "PATH" in written, written
    substitutes = {"FILE": str(request), "PATH": manifest}
    monkeypatch.setattr("sys.argv", [substitutes.get(token, token) for token in written] + ["--format", "json"])
    capsys.readouterr()
    main()
    document = json.loads(capsys.readouterr().out)
    return document["rows"] if "rows" in document else document["elements"]


def _assert_carries_the_sentence_once_at_its_end(refused: dict[str, Any]) -> str:
    """The message with the sentence removed — which is what the refusal said before the sentence existed."""
    from swcraft_tools.editing.read import CLI_ANSWERS_SENTENCE

    assert refused["error"] == "over-budget", refused
    message = refused["message"]
    assert message.endswith(f"; {CLI_ANSWERS_SENTENCE}"), message
    assert message.count(CLI_ANSWERS_SENTENCE) == 1
    return message.removesuffix(f"; {CLI_ANSWERS_SENTENCE}")


@pytest.mark.parametrize("case", sorted(_CLI_SHAPED_REQUESTS))
def test_a_paged_refusal_of_a_layer_index_names_the_cli_and_keeps_its_hints(
    case: str, path_project: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over the budget, a layer `index` read gains the sentence; the message before it and the hints are unchanged."""
    import swcraft_tools.editing.read as read_module

    request = _CLI_SHAPED_REQUESTS[case]
    answered = handle_request(request, project=path_project)
    assert answered["response"] == "read", answered
    assert len(answered["value"]["identities"]) > 1, "a page hint needs more than one row"
    monkeypatch.setattr(read_module, "RESPONSE_BUDGET_WIRE_BYTES", measure(answered) - 1)
    monkeypatch.setattr(read_module, "HINT_PAGE_SIZE", 1)
    refused = handle_request(request, project=path_project)
    base = _assert_carries_the_sentence_once_at_its_end(refused)
    assert base == str(
        OverBudget(address=Address(layer="swc"), measured=read_module.Measured(**refused["measured"]), hints=())
    )
    assert refused["hints"] == [request | {"limit": 1}]
    assert str(path_project.resolved_project_root) not in refused["message"]


def test_a_join_ceiling_refusal_names_the_cli_and_still_carries_no_hint(
    path_project: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The join-ceiling refusal is the second refusal of the CLI's shape: the sentence, after its own words."""
    import swcraft_tools.editing.read as read_module

    _fan_out(path_project)
    rows = handle_request(PILOT_JOIN_REQUEST, project=path_project)["value"]["identities"]
    monkeypatch.setattr(read_module, "JOIN_ROW_CEILING", len(rows) - 1)
    for request in (PILOT_JOIN_REQUEST, PILOT_JOIN_REQUEST | {"limit": 1}):
        refused = handle_request(request, project=path_project)
        base = _assert_carries_the_sentence_once_at_its_end(refused)
        assert base.endswith("narrow the outer read or a joined read with `where`"), base
        assert "hints" not in refused
        assert str(path_project.resolved_project_root) not in refused["message"]


@pytest.mark.parametrize("case", sorted(_CLI_SHAPED_REQUESTS))
def test_the_refused_request_written_to_a_file_gives_the_cli_the_whole_answer(
    case: str, path_project: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    """The CLI, with no response budget, answers the request whole without `limit`/`after`; the budget stays lowered."""
    import swcraft_tools.editing.read as read_module

    request = _CLI_SHAPED_REQUESTS[case]
    whole = handle_request(request, project=path_project)["value"]["identities"]
    monkeypatch.setattr(read_module, "RESPONSE_BUDGET_WIRE_BYTES", 10)
    _assert_carries_the_sentence_once_at_its_end(handle_request(request | {"limit": 2}, project=path_project))
    assert _cli_answer(request, path_project, tmp_path, monkeypatch, capsys) == whole
    assert whole, "the equality is vacuous on an empty answer"


@pytest.mark.parametrize(
    "where",
    [
        pytest.param([{"field": "derived.partitions.core", "exists": True}], id="a-derived-not-asked-for"),
        pytest.param([{"field": "derived.effective_level.grade", "equals": "B"}], id="a-path-the-shape-lacks"),
    ],
)
def test_a_where_over_a_derived_value_is_refused_alike_by_the_cli(
    where: list[dict[str, Any]], path_project: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    """The two refusals of a derived clause: ``unknown-field`` here, exit 1 there, one sentence on both surfaces."""
    from swcraft_tools.cli import main

    body = {"address": {"layer": "swc"}, "form": "index", "derived": ["effective_level"], "where": where}
    refused = handle_request({"operation": "read", **body}, project=path_project)
    assert refused["error"] == "unknown-field", refused
    request = tmp_path / "refused-request.json"
    request.write_text(json.dumps(body), encoding="utf-8", newline="\n")
    manifest = str(Path(path_project.resolved_project_root) / "swcraft.yaml")
    monkeypatch.setattr("sys.argv", ["swcraft", "query", "--request", str(request), "--project", manifest])
    capsys.readouterr()
    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == 1
    assert capsys.readouterr().err.strip().endswith(refused["message"])


@pytest.fixture(scope="module")
def question_bench(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The agent task benchmark's small bench, copied once for the module."""
    return copy_agent_task_bench(tmp_path_factory.mktemp("absence")) / "swcraft.yaml"


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            {
                "address": {"layer": "swc"},
                "form": "count",
                "derived": ["partitions"],
                "where": [{"field": "derived.partitions.partition", "exists": False}],
            },
            id="no-partition",
        ),
        pytest.param(
            {
                "address": {"layer": "swc"},
                "members": "ports",
                "form": "count",
                "derived": ["unconnected"],
                "where": [{"field": "derived.unconnected.direction", "exists": False}],
            },
            id="not-unconnected",
        ),
        pytest.param(
            {
                "address": {"layer": "swc"},
                "form": "count",
                "derived": ["partitions"],
                "where": [{"field": "derived.partitions.core", "equals": None}],
            },
            id="equals-null-at-a-nullable-leaf",
        ),
    ],
)
def test_absence_over_a_set_valued_value_is_refused_on_both_surfaces(
    body: dict[str, Any], question_bench: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    """An absence clause over a set-valued value is refused on both surfaces, not answered with a silent 0.

    A value with no value yields no row, so on the bench (7 components, 6 partitioned) it answered 0
    where 1 is right. ``unknown-field`` here; ``swcraft query --request`` exits 1 with the same sentence.
    """
    from swcraft_tools.cli import main

    assert (
        handle_request({"operation": "read", "address": {"layer": "swc"}, "form": "count"}, project=question_bench)[
            "count"
        ]
        == 7
    )
    refused = handle_request({"operation": "read", **body}, project=question_bench)
    assert refused["error"] == "unknown-field", refused
    assert "a computed value with no value yields no row" in refused["message"]
    assert "'none' is the layer's index minus these rows" in refused["message"]
    request = tmp_path / "absence.json"
    request.write_text(json.dumps({**body, "form": "index"}), encoding="utf-8", newline="\n")
    monkeypatch.setattr("sys.argv", ["swcraft", "query", "--request", str(request), "--project", str(question_bench)])
    capsys.readouterr()
    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == 1
    assert capsys.readouterr().err.strip().endswith(refused["message"])


@pytest.mark.parametrize(
    "clause",
    [
        pytest.param({"field": "derived.core.core", "exists": False}, id="exists-false"),
        pytest.param({"field": "derived.core.core", "equals": None}, id="equals-null"),
    ],
)
def test_absence_over_a_single_valued_value_is_answered(clause: dict[str, Any], question_bench: Path) -> None:
    """``core`` is one row per task, null where the core does not resolve: absence is a filter (answered 0)."""
    body = {"address": {"layer": "tasks"}, "form": "count", "derived": ["core"], "where": [clause]}
    answered = handle_request({"operation": "read", **body}, project=question_bench)
    assert answered["response"] == "count" and answered["count"] == 0, answered


@pytest.mark.parametrize(
    "request_body",
    [
        pytest.param({"address": {"layer": "swc"}}, id="layer-summary-by-default"),
        pytest.param({"address": {"layer": "swc"}, "form": "summary"}, id="layer-summary"),
        pytest.param({"address": {"layer": "swc", "element": "ExampleConsumerSWC"}}, id="element"),
        pytest.param(
            {"address": {"layer": "swc", "element": "ExampleConsumerSWC"}, "form": "index"}, id="element-index"
        ),
        pytest.param(
            {
                "address": {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "runnables"}]},
                "form": "index",
            },
            id="collection-index",
        ),
    ],
)
def test_a_refusal_the_cli_cannot_answer_does_not_name_it(
    request_body: dict[str, Any], path_project: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `summary` read, or an address below a layer: the CLI answers neither, so no sentence."""
    import swcraft_tools.editing.read as read_module

    monkeypatch.setattr(read_module, "RESPONSE_BUDGET_WIRE_BYTES", 10)
    refused = handle_request({"operation": "read", **request_body}, project=path_project)
    assert refused["error"] == "over-budget", refused
    assert "swcraft query" not in refused["message"]
    assert refused["message"].endswith("it is refused rather than truncated"), refused["message"]


def test_a_discover_refusal_does_not_name_the_cli(path_project: Any) -> None:
    """`discover` refuses through the same class, and the sentence is never added in its constructor."""
    refused = handle_request({"operation": "discover", "form": "full"}, project=path_project)
    assert refused["error"] == "over-budget", refused
    assert "swcraft query" not in refused["message"]


# The requirements layer's computed values through the engine


@pytest.fixture(scope="module")
def requirement_bench(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return copy_agent_task_bench(tmp_path_factory.mktemp("requirements")) / "swcraft.yaml"


def test_the_three_requirement_values_are_answered_together(requirement_bench: Path) -> None:
    """``allocation`` beside ``stale_links``: the product, one row per stale link, each carrying the allocation."""
    answer = _rows(requirement_bench, {"layer": "requirements"}, ["allocation", "stale_links"])
    assert answer["response"] == "read", answer
    rows = answer["value"]["identities"]
    assert [row["derived"]["stale_links"]["element"] for row in rows] == [
        "IBrakeDiagnostics",
        "IBrakeTemperature",
        "IThermalProtectionStatus",
    ]
    assert {row["element"] for row in rows} == {"REQ_BTP_TEMPERATURE_RANGE"}
    assert all(row["derived"]["allocation"]["allocated"] is True for row in rows)


def test_realised_by_pages_one_requirements_links_one_row_each(requirement_bench: Path) -> None:
    """``realised_by`` is one row per link, paged in order.

    ``where`` narrows to the requirement and ``limit``/``after`` page its links; the pages together are the unpaged
    answer, in order.
    """
    where = [{"field": "id", "equals": "REQ_BTP_TEMPERATURE_RANGE"}]
    whole = _rows(requirement_bench, {"layer": "requirements"}, ["realised_by"], where=where)
    assert whole["response"] == "read", whole
    expected = whole["value"]["identities"]
    assert len(expected) > 1, expected
    paged: list[dict[str, Any]] = []
    extra: dict[str, Any] = {"where": where, "limit": 1}
    while True:
        page = _rows(requirement_bench, {"layer": "requirements"}, ["realised_by"], **extra)
        assert page["response"] == "read", page
        assert len(page["value"]["identities"]) == 1, page
        paged.extend(page["value"]["identities"])
        if "next" not in page["page"]:
            break
        extra = {"where": where, "limit": 1, "after": page["page"]["next"]}
    assert paged == expected


@pytest.mark.parametrize("name", ["realised_by", "allocation", "stale_links"])
@pytest.mark.parametrize(
    ("address", "members"), [({"layer": "swc"}, None), ({"layer": "requirements"}, "derived_from")]
)
def test_a_requirement_value_elsewhere_is_a_schema_violation(
    requirement_bench: Path, name: str, address: dict[str, Any], members: str | None
) -> None:
    extra = {} if members is None else {"members": members}
    answer = _rows(requirement_bench, address, [name], **extra)
    assert answer["error"] == "schema-violation", answer
    assert "which is computed at the elements of layer 'requirements'" in answer["message"]
