"""The requirements import's summary, its plan digest and the answers an applied run stores in the manifest.

The vectors under ``summary/`` are the summary of the committed Sphinx-Needs build under the answers
:data:`BUILD_ANSWERS` drafts, on an empty model and on the model the first import leaves; they are change detectors,
never correctness proofs: regenerate them deliberately, after reading the difference, with
``.venv/bin/python -m pytest packages/tools/tests/test_requirements_import_summary.py --regenerate-fixtures``.
Every other case is a small synthetic document written out in the test.
"""

from __future__ import annotations

import dataclasses
import json
import os
import stat
import tempfile
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from model_builders import need, needs_document, own_names, own_names_source, parse_own_names
from model_files import make_empty_model_root
from repo_paths import REQUIREMENTS_INTERCHANGE_FIXTURES
from swcraft_tools.project import RequirementsImportAnswers, SourceAnswers
from swcraft_tools.requirements_answers import DRAFT_ANSWERS, block_replaced
from swcraft_tools.requirements_import import (
    NO_VERSION,
    SUMMARY_SCHEMA_RESOURCE,
    DeliveryVersion,
    ImportPlan,
    apply_requirements_import,
    delivery_version,
    manifest_write,
    plan_requirements_import,
    raw_needs,
    render_report,
    summary,
    summary_example,
)
from swcraft_tools.requirements_interchange import SelectedNeeds, parse_needs_text
from swcraft_tools.requirements_sources import Placing, SourceAnswer, read_requirements_layer
from swcraft_tools.requirements_survey import document_json, survey
from symlink_support import symlink_or_skip

SUMMARIES = REQUIREMENTS_INTERCHANGE_FIXTURES / "summary"
SPHINX_BUILD = REQUIREMENTS_INTERCHANGE_FIXTURES / "sphinx-build" / "needs.json"

#: The build's project, the key of its one source.
BRAKE = "Brake system requirements"

#: The project the build is delivered under once its team renames it: the rename vector's.
RENAMED = "Brake system requirements 2"

#: Each vector's file name under :data:`SUMMARIES`.
VECTORS = ("first-import.json", "re-import.json", "rename.json")

#: Every answer the build asks for, some fields kept for the assistant.
BUILD_ANSWERS = SourceAnswers(
    project=BRAKE,
    file="needs.json",
    types={"swreq": "requirement", "sysreq": "requirement", "test": "not imported"},
    asil={"safety": {}},
    parent=["parent"],
    document=["docname"],
    status={"status": {"approved": "kept", "open": "kept", "obsolete": "removes"}},
    context=["rev", "reviewer"],
)

#: The summary source's counts of what the import does with the requirements of other sources and of none.
_OTHER_SOURCES_COUNTS = ("keptAsStub", "leftOutShared", "takenOver", "withoutSource")

#: A manifest with no block, as the vectors' project holds it.
MANIFEST = "name: summary-vectors\nmodel_root: model\n"


@cache
def _validator() -> Draft202012Validator:
    return Draft202012Validator(
        json.loads((files("swcraft_tools") / SUMMARY_SCHEMA_RESOURCE).read_text(encoding="utf-8"))
    )


def _draft(source: SourceAnswers) -> SourceAnswers:
    """*source*'s answers as a draft on stdin holds them: without ``project`` and ``file``, which the import writes."""
    return SourceAnswers(**{name: getattr(source, name) for name in DRAFT_ANSWERS})


def _answers(source: SourceAnswers, key: str = BRAKE) -> RequirementsImportAnswers:
    return RequirementsImportAnswers(sources={key: source})


def _planned(
    root: Path,
    text: str,
    answers: RequirementsImportAnswers,
    *,
    baseline: DeliveryVersion | None = None,
    draft: SourceAnswers | None = None,
    placing: Placing | None = None,
) -> tuple[dict[str, Any], ImportPlan, SelectedNeeds]:
    """The raw needs, the dry run's plan and the needs read of *text* under *answers*, as the command makes them.

    *draft* and *placing* are what the command reads from stdin and from the model and its source options.
    """
    selected = parse_needs_text(text, answers, file_name="needs.json", draft=draft, placing=placing)
    raw = raw_needs(text)
    version = baseline or delivery_version(selected) or NO_VERSION
    plan = plan_requirements_import(root, selected, baseline=version, example=summary_example(raw, selected))
    return raw, plan, selected


def _summary(
    root: Path,
    text: str,
    answers: RequirementsImportAnswers,
    stored: RequirementsImportAnswers | None = None,
    *,
    manifest: Path | None = None,
    draft: SourceAnswers | None = None,
    placing: Placing | None = None,
) -> dict[str, Any]:
    """The summary the command prints for *text* under *answers*, *stored* the block before the run."""
    raw, plan, selected = _planned(root, text, answers, draft=draft, placing=placing)
    stored = stored or RequirementsImportAnswers()
    if manifest is not None:
        write = manifest_write(manifest, stored, selected, file_name="needs.json")
        plan = ImportPlan(**{**plan.__dict__, "manifest": write})
    document = summary(raw, plan, selected, stored=stored, file_name="needs.json")
    _validator().validate(json.loads(document_json(document)))
    return document


def _vector_project(base: Path) -> tuple[Path, Path]:
    root = make_empty_model_root(base)
    manifest = base / "swcraft.yaml"
    manifest.write_text(MANIFEST, encoding="utf-8", newline="\n")
    return root, manifest


def _vectors() -> dict[str, str]:
    """Each vector's name and its text, computed in a scratch project.

    The first import is the form's: an empty block and the answers as the draft on stdin; the second reads the ids
    each source holds, as the command does; the rename is the same build under the project :data:`RENAMED`, answered
    a new version of its source, which changes no requirement and still rewrites the manifest.
    """
    text = SPHINX_BUILD.read_text(encoding="utf-8")
    answers = _answers(BUILD_ANSWERS)
    empty = RequirementsImportAnswers()
    with tempfile.TemporaryDirectory() as scratch:
        root, manifest = _vector_project(Path(scratch))
        first = document_json(_summary(root, text, empty, manifest=manifest, draft=_draft(BUILD_ANSWERS)))
        raw, plan, selected = _planned(root, text, empty, draft=_draft(BUILD_ANSWERS))
        write = manifest_write(manifest, empty, selected, file_name="needs.json")
        apply_requirements_import(ImportPlan(**{**plan.__dict__, "manifest": write}))
        held = read_requirements_layer(root).by_source()
        again = document_json(_summary(root, text, answers, answers, manifest=manifest, placing=Placing(held)))
        renamed = text.replace(json.dumps({"project": BRAKE})[1:-1], json.dumps({"project": RENAMED})[1:-1], 1)
        placing = Placing(held, SourceAnswer("new version", BRAKE))
        rename = document_json(_summary(root, renamed, answers, answers, manifest=manifest, placing=placing))
    return dict(zip(VECTORS, (first, again, rename), strict=True))


class TestTheVectors:
    @pytest.mark.parametrize("name", VECTORS)
    def test_the_summary_of_the_committed_build_equals_its_vector(self, name: str) -> None:
        assert (SUMMARIES / name).read_text(encoding="utf-8") == _vectors()[name]

    @pytest.mark.parametrize("name", VECTORS)
    def test_each_vector_is_what_the_schema_accepts(self, name: str) -> None:
        _validator().validate(json.loads((SUMMARIES / name).read_text(encoding="utf-8")))

    def test_the_first_import_stores_the_answers_and_the_second_changes_nothing(self) -> None:
        first, again = (
            json.loads((SUMMARIES / name).read_text(encoding="utf-8"))
            for name in ("first-import.json", "re-import.json")
        )
        assert (first["answersChange"], first["source"]["heldRequirements"], first["plan"]["counts"]["added"]) == (
            True,
            0,
            4,
        )
        assert (again["answersChange"], again["source"]["heldRequirements"]) == (False, 4)
        assert set(again["plan"]["counts"].values()) == {0}
        assert (first["plan"]["changesNothing"], again["plan"]["changesNothing"]) == (False, True)
        assert first["delivery"] == {"version": "SYS-2.1", "origin": "file"}

    def test_the_rename_changes_no_requirement_and_still_writes_the_manifest(self) -> None:
        rename = json.loads((SUMMARIES / "rename.json").read_text(encoding="utf-8"))
        assert set(rename["plan"]["counts"].values()) == {0}
        assert rename["answersChange"] is False
        assert rename["plan"]["changesNothing"] is False
        assert rename["source"]["rename"] == {"from": BRAKE, "to": RENAMED}
        assert rename["source"]["recognisedBy"] == "new version"

    def test_the_first_import_is_the_first_source_and_the_second_is_recognised_by_its_ids(self) -> None:
        first, again = (
            json.loads((SUMMARIES / name).read_text(encoding="utf-8"))["source"]
            for name in ("first-import.json", "re-import.json")
        )
        assert (first["key"], first["recognisedBy"], first["recordedFile"]) == (BRAKE, "first source", None)
        assert (again["key"], again["recognisedBy"], again["recordedFile"]) == (BRAKE, "shared ids", "needs.json")
        for source in (first, again):
            assert source["rename"] is None
            assert [source[name] for name in _OTHER_SOURCES_COUNTS] == [0, 0, 0, 0]
            assert source["orphanKeys"] == []


class TestTheFields:
    def test_not_kept_lists_the_team_fields_no_answer_names_in_file_order_and_the_build_s_keys_apart(
        self, tmp_path: Path
    ) -> None:
        text = json.dumps(needs_document(need("SWR-1", owner="me", lineno=3, rev="2"), need("SWR-2", priority="low")))
        answers = own_names(text, context=("rev",))
        document = _summary(make_empty_model_root(tmp_path), text, answers)
        assert document["notKept"] == {"names": ["owner", "priority"], "count": 2}
        assert document["builtKeys"] == {"names": ["lineno"], "count": 1}
        assert document["kept"] == ["type", "rev"]

    def test_a_field_no_read_need_fills_is_counted_apart_and_one_filled_once_is_named(self, tmp_path: Path) -> None:
        text = json.dumps(
            needs_document(
                need("SWR-1", layout=None, style="", tags=[], owner="", lineno=3),
                need("SWR-2", layout=None, owner="me", spec={}),
                need("TC-1", type="test", layout="wide", style="bold"),
            )
        )
        document = _summary(make_empty_model_root(tmp_path), text, own_names(text, not_imported=("test",)))
        assert document["notKept"] == {"names": ["owner", "spec"], "count": 2}
        assert document["emptyKeys"] == {"names": ["layout", "style", "tags"], "count": 3}
        assert document["builtKeys"] == {"names": ["lineno"], "count": 1}

    def test_the_fields_counted_empty_are_those_the_survey_offers_in_no_list(self, tmp_path: Path) -> None:
        text = json.dumps(
            needs_document(
                need("SWR-1", layout=None, owner="", spec={}, tags=[]),
                need("SWR-2", layout="", owner="me"),
                need("TC-1", type="test", tags=["t"]),
            )
        )
        answers = own_names(text, not_imported=("test",))
        document = _summary(make_empty_model_root(tmp_path), text, answers)
        offered = {entry["key"] for entry in survey(text, answers, file_name="needs.json")["fields"]}
        assert set(document["notKept"]["names"]) <= offered
        assert set(document["emptyKeys"]["names"]) == {"layout", "tags"}
        assert offered.isdisjoint(document["emptyKeys"]["names"])

    def test_a_context_field_no_need_holds_is_named(self, tmp_path: Path) -> None:
        text = json.dumps(needs_document(need("SWR-1", rev="2")))
        document = _summary(make_empty_model_root(tmp_path), text, own_names(text, context=("rev", "gone")))
        assert document["absentContext"] == ["gone"]
        assert document["kept"] == ["type", "rev", "gone"]

    def test_the_empty_fields_are_counted_per_answer_and_per_type(self, tmp_path: Path) -> None:
        text = json.dumps(
            needs_document(
                need("SWR-1", asil="B", document="SRS"),
                need("SWR-2", document=""),
                need("SPEC-1", type="spec"),
                need("SPEC-2", type="spec", asil=None),
            )
        )
        document = _summary(make_empty_model_root(tmp_path), text, own_names(text))
        assert document["emptyFields"] == [
            {"answer": "asil", "code": "req", "count": 1},
            {"answer": "asil", "code": "spec", "count": 2},
            {"answer": "document", "code": "req", "count": 1},
            {"answer": "document", "code": "spec", "count": 2},
        ]

    def test_the_levels_carry_their_spellings_per_field(self, tmp_path: Path) -> None:
        text = json.dumps(needs_document(need("SWR-1", safety="SAFETY_B"), need("SWR-2", safety="B"), need("SWR-3")))
        answers = _answers(
            SourceAnswers(
                types={"req": "requirement"}, asil={"safety": {"SAFETY_B": "B"}}, parent=[], document=[], status={}
            ),
            "needs",
        )
        assert _summary(make_empty_model_root(tmp_path), text, answers)["asil"] == {
            "levels": [
                {
                    "level": "B",
                    "count": 2,
                    "spellings": [
                        {"field": "safety", "value": "SAFETY_B", "count": 1},
                        {"field": "safety", "value": "B", "count": 1},
                    ],
                }
            ],
            "notSet": {"count": 0, "spellings": []},
        }

    def test_held_requirements_count_this_source_s_alone(self, tmp_path: Path) -> None:
        root = make_empty_model_root(tmp_path)
        first = json.dumps(needs_document(need("SWR-1")))
        apply_requirements_import(_planned(root, first, own_names(first))[1])
        other = json.dumps(needs_document(need("SWR-1"), need("SWR-2")))
        assert _summary(root, other, own_names(other))["source"]["heldRequirements"] == 1
        foreign = json.dumps({"project": "other", **needs_document(need("SWR-1"), need("SWR-2"))})
        assert _summary(root, foreign, own_names(foreign))["source"]["heldRequirements"] == 0


def _delivery(project: str | None, *items: dict[str, Any]) -> str:
    """The text of a delivery of *items* whose ``project`` is *project*, none when ``None``."""
    document = needs_document(*items)
    return json.dumps(document if project is None else {"project": project, **document})


def _imported(root: Path, key: str, *items: dict[str, Any]) -> RequirementsImportAnswers:
    """Import *items* as the first file of the source *key* (its ``project``), and return that source's block."""
    text = _delivery(key, *items)
    answers = own_names(text)
    apply_requirements_import(_planned(root, text, answers)[1])
    answers.sources[key].file = f"{key}.json"
    return answers


class TestTheSource:
    def test_a_new_source_counts_what_it_does_with_the_other_sources_and_with_none(self, tmp_path: Path) -> None:
        root = make_empty_model_root(tmp_path)
        block = _imported(root, "sys", need("SYS-1", derived_from=["STUB-1"]), need("SYS-2"))
        _imported(root, "old", need("OLD-1"), need("OLD-2"))
        for name in ("OLD-1", "OLD-2"):
            path = root / "requirements" / f"{name}.yaml"
            text = path.read_text(encoding="utf-8")
            path.write_text(text.replace("import_source: old\n", ""), encoding="utf-8", newline="\n")
        _imported(root, "gone", need("ORPH-1"))
        text = _delivery(
            "sw",
            need("SW-1", derived_from=["SYS-1"]),
            need("OLD-1"),
            need("SYS-2", status="rejected"),
            need("STUB-1", status="rejected"),
        )
        placing = Placing(read_requirements_layer(root).by_source(), SourceAnswer("new source", "sw"))
        draft = _draft(own_names_source(json.loads(text)))
        source = _summary(root, text, block, block, draft=draft, placing=placing)["source"]
        assert (source["key"], source["recognisedBy"], source["recordedFile"], source["rename"]) == (
            "sw",
            "new source",
            None,
            None,
        )
        assert [source[name] for name in _OTHER_SOURCES_COUNTS] == [1, 1, 1, 2]
        assert source["orphanKeys"] == [{"key": "gone", "count": 1}]

    def test_a_new_version_of_another_project_names_the_rename(self, tmp_path: Path) -> None:
        root = make_empty_model_root(tmp_path)
        block = _imported(root, "sys", need("SYS-1"))
        placing = Placing(read_requirements_layer(root).by_source(), SourceAnswer("new version", "sys"))
        source = _summary(root, _delivery("sys-2", need("SYS-1")), block, block, placing=placing)["source"]
        assert (source["key"], source["recognisedBy"], source["recordedFile"], source["project"]) == (
            "sys",
            "new version",
            "sys.json",
            "sys-2",
        )
        assert source["rename"] == {"from": "sys", "to": "sys-2"}

    def test_a_file_without_project_renames_nothing(self, tmp_path: Path) -> None:
        root = make_empty_model_root(tmp_path)
        block = _imported(root, "sys", need("SYS-1"))
        placing = Placing(read_requirements_layer(root).by_source(), SourceAnswer("new version", "sys"))
        source = _summary(root, _delivery(None, need("SYS-1")), block, block, placing=placing)["source"]
        assert (source["project"], source["rename"]) == (None, None)


class TestTheExample:
    def test_the_first_need_whose_answered_fields_are_all_filled_is_shown(self, tmp_path: Path) -> None:
        text = json.dumps(
            needs_document(need("SWR-1", asil="B"), need("SWR-2", asil="C", derived_from=["SWR-1"]), need("SWR-3"))
        )
        assert _summary(make_empty_model_root(tmp_path), text, own_names(text))["example"]["need"] == "SWR-2"

    def test_with_none_filled_the_first_imported_need_is_shown(self, tmp_path: Path) -> None:
        text = json.dumps(needs_document(need("TC-1", type="test"), need("SWR-1"), need("SWR-2", asil="B")))
        answers = own_names(text, not_imported=("test",), context=("rev",))
        assert _summary(make_empty_model_root(tmp_path), text, answers)["example"]["need"] == "SWR-1"

    def test_the_delivered_side_leaves_the_build_s_keys_out_and_counts_them(self, tmp_path: Path) -> None:
        text = json.dumps(needs_document(need("SWR-1", lineno=3, is_external=False, derived_from_back=[], owner="me")))
        example = _summary(make_empty_model_root(tmp_path), text, own_names(text))["example"]
        assert example["delivered"] == {
            "id": "SWR-1",
            "title": "Title of SWR-1",
            "content": "Text of SWR-1.",
            "type": "req",
            "owner": "me",
        }
        assert example["leftOut"] == 3
        assert example["leftOutEmpty"] == 0

    def test_the_delivered_side_counts_apart_the_keys_no_read_need_fills_and_shows_one_filled_elsewhere(
        self, tmp_path: Path
    ) -> None:
        text = json.dumps(
            needs_document(
                need("SWR-1", layout=None, constraints=[], owner="", lineno=3),
                need("SWR-2", layout="", owner="me"),
                need("TC-1", type="test", constraints=["c"]),
            )
        )
        example = _summary(make_empty_model_root(tmp_path), text, own_names(text, not_imported=("test",)))["example"]
        assert example["need"] == "SWR-1"
        assert example["delivered"] == {
            "id": "SWR-1",
            "title": "Title of SWR-1",
            "content": "Text of SWR-1.",
            "type": "req",
            "owner": "",
        }
        assert (example["leftOut"], example["leftOutEmpty"]) == (1, 2)

    @pytest.mark.parametrize("held", [False, True], ids=["new", "unchanged"])
    def test_the_stored_side_is_the_file_the_apply_writes(self, tmp_path: Path, held: bool) -> None:
        root = make_empty_model_root(tmp_path)
        text = json.dumps(needs_document(need("SWR-1", asil="B", rev="2", derived_from=["SG-1"])))
        answers = own_names(text, context=("rev",))
        if held:
            apply_requirements_import(_planned(root, text, answers)[1])
        stored = _summary(root, text, answers)["example"]["stored"]
        apply_requirements_import(_planned(root, text, answers)[1])
        assert stored == (root / "requirements" / "SWR-1.yaml").read_text(encoding="utf-8")
        assert "delivered:\n  type: req\n  rev: '2'\n" in stored

    def test_a_file_importing_no_need_has_no_example(self, tmp_path: Path) -> None:
        text = json.dumps(needs_document(need("TC-1", type="test")))
        answers = own_names(text, not_imported=("test",))
        assert _summary(make_empty_model_root(tmp_path), text, answers)["example"] is None


class TestTheDigest:
    def _digest(self, root: Path, selected: SelectedNeeds, baseline: DeliveryVersion | None = None) -> str | None:
        return plan_requirements_import(root, selected, baseline=baseline or delivery_version(selected)).digest

    def test_the_same_inputs_give_the_same_digest(self, tmp_path: Path) -> None:
        root = make_empty_model_root(tmp_path)
        selected = parse_own_names(json.dumps(needs_document(need("SWR-1"))))
        assert self._digest(root, selected) == self._digest(root, selected) is not None

    def test_it_moves_when_a_file_the_plan_removes_changes(self, tmp_path: Path) -> None:
        root = make_empty_model_root(tmp_path)
        apply_requirements_import(
            plan_requirements_import(root, parse_own_names(json.dumps(needs_document(need("SWR-1"), need("SWR-2")))))
        )
        selected = parse_own_names(json.dumps(needs_document(need("SWR-1"), need("SWR-2", status="rejected"))))
        before = plan_requirements_import(root, selected)
        removed = root / "requirements" / "SWR-2.yaml"
        removed.write_text(removed.read_text(encoding="utf-8") + "# edited by hand\n", encoding="utf-8", newline="\n")
        after = plan_requirements_import(root, selected)
        assert (before.writes, before.removals) == (after.writes, after.removals) == ((), ("requirements/SWR-2.yaml",))
        assert before.digest != after.digest

    def test_it_moves_when_an_overwritten_file_changes_and_its_replacement_stays_the_same(self, tmp_path: Path) -> None:
        root = make_empty_model_root(tmp_path)
        apply_requirements_import(
            plan_requirements_import(root, parse_own_names(json.dumps(needs_document(need("SWR-1")))))
        )
        selected = parse_own_names(json.dumps(needs_document(need("SWR-1", title="New"))))
        before = plan_requirements_import(root, selected)
        held = root / "requirements" / "SWR-1.yaml"
        held.write_text(held.read_text(encoding="utf-8") + "# edited by hand\n", encoding="utf-8", newline="\n")
        after = plan_requirements_import(root, selected)
        assert before.writes == after.writes and len(after.writes) == 1
        assert before.digest != after.digest

    def test_it_moves_with_a_linking_element_the_answers_the_version_and_the_file(self, tmp_path: Path) -> None:
        root = make_empty_model_root(tmp_path)
        text = json.dumps(needs_document(need("SWR-1", asil="B")))
        selected = parse_own_names(text)
        first = self._digest(root, selected)
        assert first != self._digest(root, selected, DeliveryVersion("SRS-2", given=True))
        assert first != self._digest(root, parse_own_names(text, none=("asil",)))
        assert first != self._digest(root, parse_own_names(text.replace("Text of", "The text of")))
        (root / "swc" / "A.yaml").write_text("name: A\ntype: application\n", encoding="utf-8", newline="\n")
        assert first != self._digest(root, selected)

    def test_it_moves_with_the_source_answer_while_the_plan_stays_the_same(self, tmp_path: Path) -> None:
        root = make_empty_model_root(tmp_path)
        selected = parse_own_names(json.dumps(needs_document(need("SWR-1"))))
        plans = [
            plan_requirements_import(root, dataclasses.replace(selected, recognised_by=by))
            for by in ("first source", "new version", "new source")
        ]
        assert {(plan.writes, plan.removals) for plan in plans} == {(plans[0].writes, ())}
        assert len({plan.digest for plan in plans}) == 3

    def test_a_plan_with_no_delivery_version_has_none_and_keeps_the_held_baselines(self, tmp_path: Path) -> None:
        root = make_empty_model_root(tmp_path)
        apply_requirements_import(
            plan_requirements_import(root, parse_own_names(json.dumps(needs_document(need("SWR-1")))))
        )
        selected = parse_own_names(json.dumps(needs_document(need("SWR-1"), need("SWR-2"), baseline="")))
        result = plan_requirements_import(root, selected, baseline=NO_VERSION)
        assert (result.baseline, result.digest) == (None, None)
        assert [planned.target for planned in result.writes] == ["requirements/SWR-2.yaml"]
        assert "baseline:" not in result.writes[0].text
        report = render_report(result, dry_run=True)
        assert report.startswith("Requirements import: no delivery version yet\n")
        assert "Plan:" not in report


# ---------------------------------------------------------------------------
# The answers stored by an applied run
# ---------------------------------------------------------------------------


class _Project:
    """A manifest beside a model root, and the delivery :func:`own_names` reads."""

    def __init__(self, base: Path, manifest_text: str = MANIFEST) -> None:
        self.root = make_empty_model_root(base)
        self.manifest = base / "swcraft.yaml"
        self.manifest.write_text(manifest_text, encoding="utf-8", newline="\n")
        self.text = json.dumps(needs_document(need("SWR-1"), need("SWR-2", status="rejected")))
        self.answers = own_names(self.text)
        self.selected = parse_needs_text(self.text, self.answers, file_name="needs.json")

    def plan(self) -> ImportPlan:
        result = plan_requirements_import(self.root, self.selected)
        write = manifest_write(self.manifest, RequirementsImportAnswers(), self.selected, file_name="needs.json")
        return ImportPlan(**{**result.__dict__, "manifest": write})

    def held_plan(self) -> ImportPlan:
        """:meth:`plan` once ``SWR-2`` is held, so that the apply removes a file after the manifest's rename."""
        apply_requirements_import(
            plan_requirements_import(self.root, parse_own_names(json.dumps(needs_document(need("SWR-2")))))
        )
        result = self.plan()
        assert result.removals == ("requirements/SWR-2.yaml",)
        return result


def _fail_the_removal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the removal of ``SWR-2.yaml`` fail, the apply's last step."""
    real_unlink = Path.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == "SWR-2.yaml":
            raise PermissionError("injected removal failure")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)


class TestTheStoredAnswers:
    def test_an_applied_run_writes_the_block_with_the_requirements(self, tmp_path: Path) -> None:
        project = _Project(tmp_path)
        result = project.plan()
        apply_requirements_import(result)
        stored = project.answers.sources["needs"].model_copy(update={"file": "needs.json"})
        expected = block_replaced(MANIFEST, _answers(stored, "needs"))
        assert project.manifest.read_bytes() == expected.encode("utf-8")
        assert expected.startswith(MANIFEST + "requirements_import:\n")
        assert (project.root / "requirements" / "SWR-1.yaml").exists()
        assert "Answers: stored in swcraft.yaml under requirements_import." in render_report(result, dry_run=False)

    def test_answers_already_stored_write_no_manifest(self, tmp_path: Path) -> None:
        project = _Project(tmp_path)
        stored = _answers(project.answers.sources["needs"].model_copy(update={"file": "needs.json"}), "needs")
        assert manifest_write(project.manifest, stored, project.selected, file_name="needs.json") is None

    def test_a_crlf_manifest_keeps_its_line_ends(self, tmp_path: Path) -> None:
        project = _Project(tmp_path)
        project.manifest.write_bytes(MANIFEST.replace("\n", "\r\n").encode("utf-8"))
        apply_requirements_import(project.plan())
        data = project.manifest.read_bytes()
        assert data.count(b"\n") == data.count(b"\r\n") > 2

    def test_a_failure_after_the_manifest_is_renamed_restores_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _Project(tmp_path)
        result = project.held_plan()
        before = project.manifest.read_bytes()
        _fail_the_removal(monkeypatch)
        with pytest.raises(PermissionError, match="injected removal failure"):
            apply_requirements_import(result)
        monkeypatch.undo()
        assert project.manifest.read_bytes() == before
        assert not (project.root / "requirements" / "SWR-1.yaml").exists()
        assert not list(tmp_path.rglob("*.tmp"))

    def test_a_failed_rename_of_the_manifest_restores_every_replaced_file_and_leaves_no_staged_one(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _Project(tmp_path)
        result = project.held_plan()
        before = {path: path.read_bytes() for path in (project.manifest, project.root / "requirements" / "SWR-2.yaml")}
        reached: list[Path] = []
        real_replace = os.replace

        def replace(source: Any, target: Any) -> None:
            if Path(target) == project.manifest:
                reached.append(Path(target))
                raise PermissionError("injected rename failure")
            real_replace(source, target)

        monkeypatch.setattr(os, "replace", replace)
        with pytest.raises(PermissionError, match="injected rename failure") as caught:
            apply_requirements_import(result)
        monkeypatch.undo()
        assert reached == [project.manifest]
        assert not getattr(caught.value, "__notes__", None)
        assert {path: path.read_bytes() for path in before} == before
        assert not (project.root / "requirements" / "SWR-1.yaml").exists()
        assert not list(tmp_path.rglob("*.tmp"))

    def test_a_staged_manifest_the_rollback_cannot_remove_is_named_by_its_bare_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _Project(tmp_path)
        result = project.held_plan()
        real_replace, real_unlink = os.replace, Path.unlink

        def replace(source: Any, target: Any) -> None:
            if Path(target) == project.manifest:
                raise PermissionError("injected rename failure")
            real_replace(source, target)

        def unlink(self: Path, missing_ok: bool = False) -> None:
            if self.parent == project.manifest.parent and self.name.endswith(".tmp"):
                raise PermissionError("injected unlink failure")
            real_unlink(self, missing_ok=missing_ok)

        monkeypatch.setattr(os, "replace", replace)
        monkeypatch.setattr(Path, "unlink", unlink)
        with pytest.raises(PermissionError, match="injected rename failure") as caught:
            apply_requirements_import(result)
        monkeypatch.undo()
        (staged,) = tmp_path.glob("swcraft.yaml.*.tmp")
        assert caught.value.__notes__ == [f"the rollback could not restore: {staged.name}"]

    def test_a_failed_restore_of_the_manifest_is_named_by_its_file_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _Project(tmp_path)
        result = project.held_plan()
        real_write_bytes = Path.write_bytes

        def write_bytes(self: Path, data: Any) -> int:
            if self == project.manifest:
                raise PermissionError("injected restore failure")
            return real_write_bytes(self, data)

        _fail_the_removal(monkeypatch)
        monkeypatch.setattr(Path, "write_bytes", write_bytes)
        with pytest.raises(PermissionError, match="injected removal failure") as caught:
            apply_requirements_import(result)
        monkeypatch.undo()
        assert caught.value.__notes__ == ["the rollback could not restore: swcraft.yaml"]
        assert not (project.root / "requirements" / "SWR-1.yaml").exists()

    def test_a_link_at_the_manifest_becomes_a_regular_file_and_a_rollback_puts_it_back(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _Project(tmp_path / "project")
        shared = tmp_path / "shared.yaml"
        shared.write_text(MANIFEST, encoding="utf-8", newline="\n")
        project.manifest.unlink()
        symlink_or_skip(project.manifest, shared)
        result = project.held_plan()
        assert result.manifest is not None and result.manifest.link
        assert "swcraft.yaml is a symbolic link and becomes a regular file." in render_report(result, dry_run=True)
        _fail_the_removal(monkeypatch)
        with pytest.raises(PermissionError, match="injected removal failure"):
            apply_requirements_import(result)
        monkeypatch.undo()
        assert project.manifest.is_symlink() and project.manifest.resolve() == shared.resolve()

        apply_requirements_import(result)
        assert not project.manifest.is_symlink()
        assert shared.read_text(encoding="utf-8") == MANIFEST
        assert "swcraft.yaml was a symbolic link and is a regular file now." in render_report(result, dry_run=False)

    def test_the_manifest_keeps_its_permission_bits(self, tmp_path: Path) -> None:
        project = _Project(tmp_path)
        os.chmod(project.manifest, 0o640)
        before = stat.S_IMODE(project.manifest.stat().st_mode)
        apply_requirements_import(project.plan())
        assert stat.S_IMODE(project.manifest.stat().st_mode) == before


def regenerate() -> None:
    """Rewrite the vectors under :data:`SUMMARIES`; ``--regenerate-fixtures`` calls it."""
    SUMMARIES.mkdir(parents=True, exist_ok=True)
    for path in SUMMARIES.glob("*.json"):
        path.unlink()
    for name, text in _vectors().items():
        (SUMMARIES / name).write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {SUMMARIES / name}")
