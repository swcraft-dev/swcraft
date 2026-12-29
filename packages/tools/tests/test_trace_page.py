"""The trace page's data (``writer/trace_page.py::build_trace_data``), against the model it is read from.

Every state, every reason and every kind of holder, read off :func:`trace_models.every_link_state`; the parent graph
held once (three levels, a cycle, a chain fifty deep and a graph that branches and joins at every level); what the
requirements carry that ``needs.json`` does not publish, compared with the model; and the module's boundary.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest
from repo_paths import REPO_ROOT
from swcraft_tools import trace
from swcraft_tools.model_view import ModelView
from swcraft_tools.reader import read_requirements
from swcraft_tools.writer import trace_page
from swcraft_tools.writer.trace_page import (
    CONFIRM_AGAIN,
    LINKED,
    NOT_HELD_STUB,
    NOT_HELD_UNDECLARED,
    NOT_LINKED,
    REASON_DECLARED_TWICE,
    REASON_NO_VERSION,
    REASON_NOT_A_VERSION,
    REASON_STALE,
    TraceData,
    TraceElement,
    TraceParent,
    TraceRow,
    TraceSite,
    _Classified,
    build_trace_data,
)
from trace_models import TraceModel, every_link_state, port, runnable
from view_reads import count_view_reads

_MODULE = REPO_ROOT / "packages" / "tools" / "src" / "swcraft_tools" / "writer" / "trace_page.py"


def _data(tmp_path: Path, model: TraceModel | None = None) -> TraceData:
    return build_trace_data((model or every_link_state()).write(tmp_path / "model"))


def _rows(data: TraceData, identifier: str) -> list[TraceRow]:
    return [row for row in data.rows if row.id == identifier]


def _row(data: TraceData, identifier: str) -> TraceRow:
    (row,) = _rows(data, identifier)
    return row


def _where(data: TraceData, site: TraceSite) -> tuple[str, ...]:
    """A site's holder as ``(layer, element name)`` or ``(layer, element name, member kind, member name)``."""
    element = data.elements[site.element]
    return (element.layer, element.name, *(site.member or ()))


def _sites(data: TraceData, identifier: str) -> dict[tuple[str, ...], TraceSite]:
    return {_where(data, site): site for site in data.sites if site.requirement == identifier}


def _chain(model: TraceModel, levels: int) -> None:
    """``C-0`` derived from ``C-1``, and so on up to ``C-<levels>``."""
    for level in range(levels + 1):
        parents = [f"C-{level + 1}@1"] if level < levels else []
        model.requirement(f"C-{level}", f"Level {level}", derived_from=parents)


def _diamonds(model: TraceModel, levels: int) -> None:
    """Two requirements per level, each derived from both of the level above: ``2**levels`` paths from the bottom."""
    for level in range(levels):
        parents = [f"D-{level + 1}-{side}@1" for side in "ab"] if level < levels - 1 else []
        for side in "ab":
            model.requirement(f"D-{level}-{side}", f"Level {level} {side}", derived_from=parents)


class TestTheStates:
    def test_each_requirement_has_the_state_its_sites_give_it(self, tmp_path: Path) -> None:
        data = _data(tmp_path)

        states = {row.id: row.state for row in data.rows}
        assert states == {
            "A-1": NOT_LINKED,
            "R-BAD": CONFIRM_AGAIN,
            "R-BARE": CONFIRM_AGAIN,
            "R-DOC": NOT_LINKED,
            "R-DUP": CONFIRM_AGAIN,
            "R-MIXED": LINKED,
            "R-NONE": NOT_LINKED,
            "R-OK": LINKED,
            "R-STALE": CONFIRM_AGAIN,
        }

    def test_a_stub_has_no_row_and_an_id_two_files_declare_has_two(self, tmp_path: Path) -> None:
        data = _data(tmp_path)

        assert _rows(data, "R-STUB") == []
        assert [(row.title, row.storage) for row in _rows(data, "R-DUP")] == [
            ("Twice, first", "requirements/R-DUP.yaml"),
            ("Twice, second", "requirements/R-DUP~1.yaml"),
        ]

    def test_a_confirmed_and_an_unconfirmed_member_of_one_id_in_one_holder_are_one_confirmed_site(
        self, tmp_path: Path
    ) -> None:
        data = _data(tmp_path)

        (site,) = _sites(data, "R-MIXED").values()
        assert _where(data, site) == ("swc", "Ctl", "runnable", "Step")
        assert (site.confirmed, site.reason) == (True, None)

    def test_a_requirement_linked_everywhere_at_its_version_is_linked_on_every_holder(self, tmp_path: Path) -> None:
        sites = _sites(_data(tmp_path), "R-OK")

        assert set(sites) == {("swc", "Ctl"), ("interfaces", "IFlow"), ("hardware", "Core0"), ("tasks", "Cyclic")}
        assert all(site.confirmed and site.reason is None for site in sites.values())


class TestTheReasons:
    def test_each_unconfirmed_site_carries_its_one_reason(self, tmp_path: Path) -> None:
        data = _data(tmp_path)

        reasons = {
            (site.requirement, *_where(data, site)[1:]): (site.reason, site.stated, site.current)
            for site in data.sites
            if not site.confirmed and site.held
        }
        assert reasons == {
            ("R-STALE", "Ctl", "port", "pOut"): (REASON_STALE, 1, 2),
            ("R-BARE", "Ctl", "runnable", "Step"): (REASON_NO_VERSION, None, None),
            ("R-DUP", "Other", "port", "pIn"): (REASON_DECLARED_TWICE, None, None),
            ("R-BAD", "Other", "runnable", "Run"): (REASON_NOT_A_VERSION, None, None),
        }

    @pytest.mark.parametrize("suffix", ["x", "01"])
    def test_a_suffix_that_is_no_version_is_its_own_reason(self, tmp_path: Path, suffix: str) -> None:
        model = TraceModel()
        model.requirement("R-1", "One")
        model.component("C", satisfies=[f"R-1@{suffix}"])

        (site,) = _data(tmp_path, model).sites
        assert (site.confirmed, site.reason) == (False, REASON_NOT_A_VERSION)

    def test_the_reasons_are_decided_in_their_order(self, tmp_path: Path) -> None:
        """A bare and a malformed member of an id two files declare: *declared twice*, then *not a version*."""
        model = TraceModel()
        model.requirement("R-1", "One", version=2)
        model.requirement("R-1", "Again", version=2, relative="requirements/R-1~1.yaml")
        model.requirement("R-2", "Two", version=2)
        model.requirement("R-3", "Three", version=2)
        model.component("C", satisfies=["R-1", "R-1@x", "R-2", "R-2@x", "R-3", "R-3@1"])

        reasons = {site.requirement: site.reason for site in _data(tmp_path, model).sites}
        assert reasons == {"R-1": REASON_DECLARED_TWICE, "R-2": REASON_NOT_A_VERSION, "R-3": REASON_NO_VERSION}

    def test_a_stale_version_of_any_width_is_written_exactly(self, tmp_path: Path) -> None:
        wide = 10**700
        model = TraceModel()
        model.requirement("R-1", "One", version=wide + 1)
        model.component("C", satisfies=[f"R-1@{wide}"])

        data = _data(tmp_path, model)
        (site,) = data.sites
        assert (site.reason, site.stated, site.current) == (REASON_STALE, wide, wide + 1)
        (written,) = data.to_json()["sites"]
        assert (written["stated"], written["current"]) == (str(wide), str(wide + 1))
        assert data.to_json()["rows"][0]["version"] == str(wide + 1)

    def test_a_holder_naming_one_id_at_two_stale_versions_states_its_first(self, tmp_path: Path) -> None:
        model = TraceModel()
        model.requirement("R-1", "One", version=2)
        model.component("C", satisfies=["R-1@1", "R-1@3"])

        (site,) = _data(tmp_path, model).sites
        assert (site.confirmed, site.reason, site.stated, site.current) == (False, REASON_STALE, 1, 2)

    def test_a_holder_with_many_unconfirmed_links_is_one_pass_over_its_values(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Every link of one holder stale, as after a delivery that moved every version: linear, not quadratic.

        The work is counted, not timed: the links parsed by the page's grouping and by the classification it calls,
        at four times the links, are four times as many.
        """
        parsed = {"page": 0, "classification": 0}

        def counting(module: Any, key: str) -> None:
            original = module.parse_link

            def counted(value: str) -> Any:
                parsed[key] += 1
                return original(value)

            monkeypatch.setattr(module, "parse_link", counted)

        counting(trace_page, "page")
        counting(trace, "classification")

        def work(scale: int) -> dict[str, int]:
            identifiers = [f"R-{index}" for index in range(500 * scale)]
            versions = {identifier: [2] for identifier in identifiers}
            classified = _Classified(versions, frozenset(), set(versions))
            parsed.update(page=0, classification=0)
            sites = trace_page._holder_sites(0, None, [f"{identifier}@1" for identifier in identifiers], classified)
            assert len(sites) == 500 * scale
            return dict(parsed)

        once, four_times = work(1), work(4)
        assert once["page"] > 0 and once["classification"] > 0
        assert four_times == {key: 4 * count for key, count in once.items()}


class TestWhatTheModelDoesNotHold:
    def test_a_link_to_a_stub_and_to_an_undeclared_id_are_listed_apart(self, tmp_path: Path) -> None:
        data = _data(tmp_path)

        assert {(site.requirement, *_where(data, site)[1:], site.reason) for site in data.not_held} == {
            ("R-STUB", "Ctl", "port", "pOut", NOT_HELD_STUB),
            ("R-MISSING", "Ctl", NOT_HELD_UNDECLARED),
        }
        assert all(not site.confirmed for site in data.not_held)
        assert not {"R-STUB", "R-MISSING"} & {row.id for row in data.rows}

    def test_a_stub_parent_and_a_missing_parent_name_ids_no_row_holds(self, tmp_path: Path) -> None:
        data = _data(tmp_path)

        parents = {parent.requirement: parent.confirmed for parent in _row(data, "A-1").parents if parent.requirement}
        assert parents == {"R-OK": True, "R-STALE": False, "R-STUB": False, "R-MISSING": False}
        assert not {"R-STUB", "R-MISSING"} & {row.id for row in data.rows}


class TestTheHolders:
    def test_a_port_of_one_component_and_a_runnable_of_another(self, tmp_path: Path) -> None:
        model = TraceModel()
        model.sr_interface("I", [("v", "")])
        model.requirement("R-1", "One")
        model.component("A", ports=[port("p", interface="I", satisfies=["R-1@1"])])
        model.component("B", runnables=[runnable("r", satisfies=["R-1@1"])])

        data = _data(tmp_path, model)
        assert sorted(_sites(data, "R-1")) == [("swc", "A", "port", "p"), ("swc", "B", "runnable", "r")]
        assert [(element.kind, element.name, element.storage) for element in data.elements] == [
            ("swc", "A", "swc/app/A.yaml"),
            ("swc", "B", "swc/app/B.yaml"),
        ]

    def test_an_element_form_member_of_satisfies_is_no_site(self, tmp_path: Path) -> None:
        data = _data(tmp_path)

        top = [element for element in data.elements if element.name == "Top"]
        assert top == [TraceElement("compositions", "composition", "Top", "compositions/Top.yaml")]
        assert not [site for site in data.sites if data.elements[site.element].name == "Top"]

    def test_an_element_form_parent_is_an_element_held_or_not(self, tmp_path: Path) -> None:
        data = _data(tmp_path)

        elements = [parent for parent in _row(data, "A-1").parents if parent.requirement is None]
        core = next(index for index, element in enumerate(data.elements) if element.name == "Core0")
        assert elements == [TraceParent(True, element=core), TraceParent(False, reference=("swc", "Ghost"))]
        assert data.elements[core] == TraceElement("hardware", "core", "Core0", "hardware/Core0.yaml")

    def test_an_element_only_a_parent_names_is_listed(self, tmp_path: Path) -> None:
        model = TraceModel()
        model.hardware("Mcu", "processor")
        model.requirement("R-1", "One", derived_from=["hardware:Mcu", "foo:bar", "swc:"])

        data = _data(tmp_path, model)
        assert data.elements == (TraceElement("hardware", "processor", "Mcu", "hardware/Mcu.yaml"),)
        assert _row(data, "R-1").parents == (TraceParent(True, element=0),)

    def test_two_files_declaring_one_element_are_two_elements_and_a_parent_names_the_first(
        self, tmp_path: Path
    ) -> None:
        model = TraceModel()
        model.requirement("R-1", "One")
        model.requirement("R-2", "Two", derived_from=["swc:Ctl"])
        model.component("Ctl", satisfies=["R-1@1"])
        model.put("swc/app/Ctl~1.yaml", {"name": "Ctl", "satisfies": ["R-1"]})

        data = _data(tmp_path, model)
        assert [(element.name, element.storage) for element in data.elements] == [
            ("Ctl", "swc/app/Ctl.yaml"),
            ("Ctl", "swc/app/Ctl~1.yaml"),
        ]
        assert [(site.element, site.confirmed, site.reason) for site in data.sites] == [
            (0, True, None),
            (1, False, REASON_NO_VERSION),
        ]
        assert _row(data, "R-2").parents == (TraceParent(True, element=0),)

    def test_the_elements_are_in_storage_order_and_the_rows_in_id_order(self, tmp_path: Path) -> None:
        data = _data(tmp_path)

        storages = [element.storage for element in data.elements]
        assert storages == sorted(storages)
        assert [row.id for row in data.rows] == [
            "A-1",
            "R-BAD",
            "R-BARE",
            "R-DOC",
            "R-DUP",
            "R-DUP",
            "R-MIXED",
            "R-NONE",
            "R-OK",
            "R-STALE",
        ]


class TestTheParentGraph:
    def test_three_levels_are_three_rows_each_naming_its_own_parent(self, tmp_path: Path) -> None:
        model = TraceModel()
        _chain(model, 2)

        data = _data(tmp_path, model)
        assert {row.id: [parent.requirement for parent in row.parents] for row in data.rows} == {
            "C-0": ["C-1"],
            "C-1": ["C-2"],
            "C-2": [],
        }

    def test_a_cycle_is_held_once(self, tmp_path: Path) -> None:
        """Each requirement names the other: the data holds the two members, which the page marks when they repeat."""
        model = TraceModel()
        model.requirement("R-1", "One", derived_from=["R-2@1"])
        model.requirement("R-2", "Two", derived_from=["R-1@1", "R-1@1"])

        data = _data(tmp_path, model)
        assert [row.parents for row in data.rows] == [
            (TraceParent(True, requirement="R-2"),),
            (TraceParent(True, requirement="R-1"),),
        ]

    def test_several_parents_are_in_id_order(self, tmp_path: Path) -> None:
        model = TraceModel()
        for identifier in ("P-3", "P-1", "P-2"):
            model.requirement(identifier, identifier)
        model.requirement("R-1", "One", derived_from=["P-3@1", "P-1", "P-2@1"])

        parents = _row(_data(tmp_path, model), "R-1").parents
        assert [(parent.requirement, parent.confirmed) for parent in parents] == [
            ("P-1", False),
            ("P-2", True),
            ("P-3", True),
        ]

    def test_a_deep_chain_and_a_graph_joining_at_every_level_give_a_block_linear_in_the_requirements(
        self, tmp_path: Path
    ) -> None:
        """Fifty levels of one chain, and forty of two requirements each derived from both above (2**40 paths)."""
        sizes = {}
        for name, build, levels in (("chain", _chain, 50), ("half", _diamonds, 20), ("diamonds", _diamonds, 40)):
            model = TraceModel()
            build(model, levels)
            data = _data(tmp_path / name, model)
            sizes[name] = (len(data.rows), len(json.dumps(data.to_json(), sort_keys=True)))
            assert sum(len(row.parents) for row in data.rows) == (levels if build is _chain else 4 * (levels - 1))

        for rows, size in sizes.values():
            assert size < 400 * rows, sizes
        # Twice the levels, twice the requirements: the block grows as they do, never with the paths.
        assert sizes["diamonds"][0] == 2 * sizes["half"][0]
        assert sizes["diamonds"][1] < 2.2 * sizes["half"][1], sizes


class TestTheRequirementsAsTheModelHoldsThem:
    def test_each_row_carries_its_files_texts_document_version_and_level(self, tmp_path: Path) -> None:
        """What ``needs.json`` does not publish of an incoming requirement is compared with the model here."""
        root = every_link_state().write(tmp_path / "model")
        data = build_trace_data(root)

        declared = sorted(
            (
                (r.id, r.title, r.description, r.document, r.version, r.source, r.asil)
                for r in read_requirements(str(root))
                if not r.stub
            ),
        )
        shown = sorted((r.id, r.title, r.description, r.document, r.version, r.source, r.asil) for r in data.rows)
        assert shown == declared
        assert _row(data, "R-DOC").document is None
        assert all((root / row.storage).is_file() for row in data.rows)

    def test_the_data_names_no_absolute_path(self, tmp_path: Path) -> None:
        text = json.dumps(_data(tmp_path).to_json())

        assert str(tmp_path) not in text and tmp_path.as_posix() not in text

    def test_one_model_gives_one_value_and_one_view_reads_each_layer_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = every_link_state().write(tmp_path / "model")
        reads = count_view_reads(monkeypatch)

        first = build_trace_data(ModelView(root))
        assert reads == {
            name: 1
            for name in (
                "read_requirements",
                "read_swc_model",
                "read_interfaces",
                "read_compositions",
                "read_tasks",
                "read_hardware",
            )
        }
        assert build_trace_data(str(root)) == first


def test_the_module_reads_through_the_view_and_the_trace_leaf_and_never_the_validator_or_needs_export() -> None:
    imported: set[str] = set()
    for node in ast.walk(ast.parse(_MODULE.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    assert {name for name in imported if name.startswith("swcraft_tools")} == {
        "swcraft_tools.exclusive_create",
        "swcraft_tools.model_view",
        "swcraft_tools.trace",
        "swcraft_tools.trace_address",
    }


def test_the_data_block_names_each_document_as_the_tab_does_and_by_its_value_where_two_names_are_equal(
    tmp_path: Path,
) -> None:
    model = TraceModel()
    for index, value in enumerate(("docs/score/time.rst", "docs/other/time.rst", "x/plain.rst", "x/plain.md")):
        model.requirement(f"D-{index}", "Text", document=value)
    model.requirement("D-9", "No document")
    assert build_trace_data(ModelView(model.write(tmp_path / "model"))).to_json()["documents"] == [
        ["docs/other/time.rst", "other / time"],
        ["docs/score/time.rst", "score / time"],
        ["x/plain.md", "x/plain.md"],
        ["x/plain.rst", "x/plain.rst"],
    ]


def test_the_ported_naming_rule_drops_generic_segments_and_extensions_and_grows_colliding_names() -> None:
    assert trace_page.document_names(["features/brake/requirements.md", "requirements/index.rst", "Spec A"]) == {
        "features/brake/requirements.md": "brake",
        "requirements/index.rst": "index",
        "Spec A": "Spec A",
    }
    assert trace_page.document_names(["a/same.rst", "b/a/same.rst"]) == {
        "a/same.rst": "a / same",
        "b/a/same.rst": "b / a / same",
    }
    assert trace_page.shown_document_names(["x/plain.rst", "x/plain.md", "y/other.rst"]) == {
        "x/plain.rst": "x/plain.rst",
        "x/plain.md": "x/plain.md",
        "y/other.rst": "other",
    }
