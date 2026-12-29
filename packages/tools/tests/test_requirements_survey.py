"""The survey of a needs file: its vectors, its schema, and each rule of what it lists and what it leaves open.

The vectors under ``questions/`` are the survey of the committed Sphinx-Needs build under the answers each case of
:data:`CASES` names; they are change detectors, never correctness proofs: regenerate them deliberately, after
reading the difference, with
``.venv/bin/python -m pytest packages/tools/tests/test_requirements_survey.py --regenerate-fixtures``.
Every other case is a small synthetic document written out in the test.
"""

from __future__ import annotations

import importlib
import json
from functools import cache
from importlib.resources import files
from typing import Any, NamedTuple

import pytest
from jsonschema import Draft202012Validator
from model_builders import need, needs_document
from repo_paths import REPO_ROOT, REQUIREMENTS_INTERCHANGE_FIXTURES
from swcraft_tools.project import RequirementsImportAnswers, SourceAnswers
from swcraft_tools.requirements_answers import AnswersRefused
from swcraft_tools.requirements_sources import Placing
from swcraft_tools.requirements_survey import (
    CONSEQUENCES,
    SCHEMA_RESOURCE,
    VALUE_CAP,
    document_json,
    survey,
)
from swcraft_tools.safety import ASIL_VALUES

QUESTIONS = REQUIREMENTS_INTERCHANGE_FIXTURES / "questions"
SPHINX_BUILD = REQUIREMENTS_INTERCHANGE_FIXTURES / "sphinx-build" / "needs.json"

#: The build's project, the key of its one source.
BRAKE = "Brake system requirements"

#: The answers the second case drafts for the build: every question answered, some fields kept.
BUILD_DRAFT = SourceAnswers(
    types={"swreq": "requirement", "sysreq": "requirement", "test": "not imported"},
    asil={"safety": {}},
    parent=["parent"],
    document=[],
    status={"status": {"approved": "kept", "open": "kept", "obsolete": "removes"}},
    context=["rev", "reviewer"],
)

#: A first source of another team's file, whose two requirements the model holds.
STEERING = "Steering requirements"
STEERING_HELD = {STEERING: frozenset({"STR-1", "STR-2"})}


class Case(NamedTuple):
    """One vector: the stored answers, the draft and the ids each source holds the build is surveyed under."""

    stored: RequirementsImportAnswers
    draft: SourceAnswers | None = None
    held: dict[str, frozenset[str]] | None = None


CASES: dict[str, Case] = {
    "first-import.json": Case(RequirementsImportAnswers()),
    "drafted.json": Case(RequirementsImportAnswers(), BUILD_DRAFT),
    "new-value.json": Case(
        RequirementsImportAnswers(
            sources={
                BRAKE: BUILD_DRAFT.model_copy(
                    update={"project": BRAKE, "status": {"status": {"approved": "kept", "obsolete": "removes"}}}
                )
            }
        ),
        held={BRAKE: frozenset({"SW_001", "SW_002", "SYS_001"})},
    ),
    "second-file.json": Case(
        RequirementsImportAnswers(
            sources={STEERING: BUILD_DRAFT.model_copy(update={"project": STEERING, "file": "steering.json"})}
        ),
        held=STEERING_HELD,
    ),
}


@cache
def _validator() -> Draft202012Validator:
    return Draft202012Validator(json.loads((files("swcraft_tools") / SCHEMA_RESOURCE).read_text(encoding="utf-8")))


def _survey(
    text: str,
    stored: RequirementsImportAnswers | None = None,
    draft: SourceAnswers | None = None,
    held: dict[str, frozenset[str]] | None = None,
) -> Any:
    placing = Placing(held or {})
    document = survey(text, stored or RequirementsImportAnswers(), draft, file_name="needs.json", placing=placing)
    _validator().validate(json.loads(document_json(document)))
    return document


def _text(*needs: dict[str, Any], **envelope: Any) -> str:
    return json.dumps({**envelope, **needs_document(*needs)})


def _stored(**answers: Any) -> RequirementsImportAnswers:
    return RequirementsImportAnswers(sources={"needs": SourceAnswers(**answers)})


def _vector(name: str) -> str:
    case = CASES[name]
    text = SPHINX_BUILD.read_text(encoding="utf-8")
    placing = Placing(case.held or {})
    return document_json(survey(text, case.stored, case.draft, file_name="needs.json", placing=placing))


class TestTheVectors:
    @pytest.mark.parametrize("name", sorted(CASES))
    def test_the_survey_of_the_committed_build_equals_its_vector(self, name: str) -> None:
        assert (QUESTIONS / name).read_text(encoding="utf-8") == _vector(name)

    @pytest.mark.parametrize("name", sorted(CASES))
    def test_each_vector_is_what_the_schema_accepts(self, name: str) -> None:
        _validator().validate(json.loads((QUESTIONS / name).read_text(encoding="utf-8")))

    def test_the_first_import_asks_every_field_question_but_the_one_settled_by_name(self) -> None:
        document = json.loads((QUESTIONS / "first-import.json").read_text(encoding="utf-8"))
        assert [(q["topic"], q["reason"]) for q in document["openQuestions"]] == [
            ("types", "first import"),
            ("asil", "first import"),
            ("parent", "first import"),
            ("document", "first import"),
            ("status", "new value"),
        ]
        assert document["answers"]["status"] == {"answer": {"status": {}}, "origin": "settled by name"}

    def test_a_drafted_build_leaves_nothing_open(self) -> None:
        document = json.loads((QUESTIONS / "drafted.json").read_text(encoding="utf-8"))
        assert document["openQuestions"] == []
        assert {entry["origin"] for entry in document["answers"].values()} == {"draft"}

    def test_a_new_value_of_a_stored_field_is_the_one_question(self) -> None:
        document = json.loads((QUESTIONS / "new-value.json").read_text(encoding="utf-8"))
        assert document["openQuestions"] == [
            {"topic": "status", "reason": "new value", "field": "status", "values": [{"value": "open", "count": 2}]}
        ]
        assert document["answers"]["status"]["origin"] == "stored"
        assert (document["source"]["key"], document["source"]["recognisedBy"]) == (BRAKE, "shared ids")

    def test_a_second_team_s_file_asks_the_source_question_and_lists_the_known_source(self) -> None:
        document = json.loads((QUESTIONS / "second-file.json").read_text(encoding="utf-8"))
        assert document["source"] == {
            "project": BRAKE,
            "key": None,
            "recognisedBy": None,
            "known": [
                {"key": STEERING, "project": STEERING, "file": "steering.json", "heldRequirements": 2, "sharedIds": 0}
            ],
            "proposedName": BRAKE,
        }
        assert document["openQuestions"][0] == {
            "topic": "source",
            "reason": "another project",
            "field": BRAKE,
            "values": [],
        }


class TestTheFieldList:
    def test_one_list_in_file_order_without_identity_mirrors_and_the_build_s_keys_but_docname(self) -> None:
        raw = need("SWR-1", zeta="z", docname="index", lineno=4, alpha=["x"], verifies_back=["T-1"], blank="")
        document = _survey(_text(raw))
        assert [entry["key"] for entry in document["fields"]] == ["zeta", "docname", "alpha"]
        assert document["contextQuestion"] == {"optional": True, "choices": ["zeta", "docname", "alpha"]}

    def test_each_field_carries_how_many_needs_fill_it_and_the_first_value(self) -> None:
        document = _survey(_text(need("SWR-1", rev=""), need("SWR-2", rev="2"), need("SWR-3", rev="3")))
        assert document["fields"] == [{"key": "rev", "filled": 2, "example": "2"}]

    def test_no_list_offers_a_field_every_read_need_leaves_empty_and_one_filled_once_is_offered(self) -> None:
        text = _text(
            need("SWR-1", layout=None, style="", tags=[], owner="", spec={}),
            need("SWR-2", layout=None, style=[], owner="me"),
            need("TC-1", type="test", layout="wide", style="bold", tags=["t"]),
        )
        document = _survey(text, _stored(types={"req": "requirement", "test": "not imported"}))
        assert [entry["key"] for entry in document["fields"]] == ["owner", "spec"]
        assert document["contextQuestion"]["choices"] == ["owner", "spec"]

    def test_the_context_choices_hold_a_field_an_answer_names_beyond_the_list(self) -> None:
        stored = _stored(types={"req": "requirement"}, document=["gone"], context=["rationale", "gone"])
        document = _survey(_text(need("SWR-1", rationale="why")), stored)
        assert document["contextQuestion"]["choices"] == ["rationale", "gone"]


class TestTheTypesAndTheKeys:
    def test_types_largest_count_first_then_first_occurrence(self) -> None:
        needs = [need("A-1", type="a"), need("B-1", type="b"), need("C-1", type="c"), need("C-2", type="c")]
        document = _survey(_text(*needs, need("B-2", type="b")))
        assert [(entry["name"], entry["count"]) for entry in document["types"]] == [("b", 2), ("c", 2), ("a", 1)]
        assert document["types"][0]["example"] == "Title of B-1"

    def test_every_type_name_is_collected_several_and_none(self) -> None:
        needs = [
            need("A-1", type="a", type_name="Alpha"),
            need("A-2", type="a", type_name="First"),
            need("A-3", type="a", type_name="Alpha"),
            need("B-1", type="b"),
        ]
        document = _survey(_text(*needs))
        assert {entry["name"]: entry["typeNames"] for entry in document["types"]} == {"a": ["Alpha", "First"], "b": []}

    def test_a_key_counts_its_values_caps_their_list_and_states_their_number(self) -> None:
        needs = [need(f"SWR-{index}", state=f"s{index % 60}") for index in range(120)]
        (state,) = [entry for entry in _survey(_text(*needs))["keys"] if entry["key"] == "state"]
        assert (state["held"], state["filled"], state["distinctValues"], len(state["values"])) == (120, 120, 60, 50)
        assert state["values"][0] == {"value": "s0", "count": 2}

    def test_a_list_counts_each_item_as_a_value_and_a_link_field_is_labelled(self) -> None:
        text = json.dumps(
            {
                "current_version": "SRS-1",
                "versions": {
                    "SRS-1": {
                        "needs": {
                            "SWR-1": need("SWR-1", parent=["S-1", "S-2"]),
                            "SWR-2": need("SWR-2", parent=["S-1"]),
                        },
                        "needs_schema": {"properties": {"parent": {"field_type": "links"}}},
                    }
                },
            }
        )
        (parent,) = [entry for entry in _survey(text)["keys"] if entry["key"] == "parent"]
        assert parent["linkField"] is True
        assert parent["values"] == [{"value": "S-1", "count": 2}, {"value": "S-2", "count": 1}]

    def test_a_key_s_fate_follows_the_answers_in_effect(self) -> None:
        stored = _stored(types={"req": "requirement"}, asil={}, parent=[], document=["docname"], status={})
        document = _survey(_text(need("SWR-1", docname="index", rev="1")), stored, SourceAnswers(context=["rev"]))
        fates = {entry["key"]: entry["fate"] for entry in document["keys"]}
        assert (fates["docname"], fates["rev"], fates["id"]) == ("field", "kept", "identity")


class TestTheOpenQuestions:
    def test_an_open_question_lists_every_value_with_its_count_past_the_display_cap(self) -> None:
        needs = [need(f"SWR-{index}", state=f"s{index}") for index in range(VALUE_CAP + 10)]
        stored = _stored(types={"req": "requirement"}, asil={}, parent=[], document=[], status={"state": {}})
        (question,) = _survey(_text(*needs), stored)["openQuestions"]
        assert (question["topic"], question["reason"], question["field"]) == ("status", "new value", "state")
        assert len(question["values"]) == VALUE_CAP + 10
        assert question["values"][0] == {"value": "s0", "count": 1}

    def test_a_file_of_another_project_is_surveyed_with_the_source_question_first(self) -> None:
        stored = RequirementsImportAnswers(sources={"brake": SourceAnswers(project="Brake")})
        document = _survey(_text(need("SWR-1"), project="Other"), stored)
        assert (document["source"]["key"], document["source"]["proposedName"]) == (None, "Other")
        assert document["openQuestions"][0] == {
            "topic": "source",
            "reason": "another project",
            "field": "Other",
            "values": [],
        }

    def test_context_is_never_an_open_question(self) -> None:
        stored = _stored(types={"req": "requirement"}, asil={}, parent=[], document=[], status={})
        assert _survey(_text(need("SWR-1", rationale="why")), stored)["openQuestions"] == []


class TestTheDraft:
    def test_the_draft_replaces_an_answer_whole_and_one_it_leaves_out_stays_stored(self) -> None:
        stored = _stored(types={"req": "requirement"}, asil={"safety": {"S_B": "B"}}, parent=[], document=[], status={})
        document = _survey(_text(need("SWR-1", level="B")), stored, SourceAnswers(asil={"level": {}}))
        assert document["answers"]["asil"] == {"answer": {"level": {}}, "origin": "draft"}
        assert document["answers"]["parent"] == {"answer": [], "origin": "stored"}
        assert document["answers"]["types"] == {"answer": {"req": "requirement"}, "origin": "stored"}

    def test_a_draft_the_meaning_checks_refuse_names_the_key_path_it_would_be_stored_at(self) -> None:
        draft = SourceAnswers(types={"req": "maybe"})
        with pytest.raises(AnswersRefused) as caught:
            survey(_text(need("SWR-1")), RequirementsImportAnswers(), draft, file_name="n.json")
        assert str(caught.value).startswith("requirements_import.sources.n.types.req: 'maybe' is no answer for a type")


class TestTheClashes:
    def test_the_clash_count_and_the_first_ids_under_a_draft(self) -> None:
        needs = [need(f"SWR-{index}", docname="index", team_doc=f"D{index}") for index in range(7)]
        needs += [need("SWR-agree", docname="same", team_doc="same"), need("SWR-one", docname="index")]
        stored = _stored(types={"req": "requirement"}, asil={}, parent=[], document=[], status={})
        document = _survey(_text(*needs), stored, SourceAnswers(document=["docname", "team_doc"]))
        assert document["clashes"] == [
            {
                "answer": "document",
                "count": 7,
                "firstIds": ["SWR-0", "SWR-1", "SWR-2", "SWR-3", "SWR-4"],
                "first": {
                    "need": "SWR-0",
                    "fields": [{"field": "docname", "value": "index"}, {"field": "team_doc", "value": "D0"}],
                },
            }
        ]

    def test_two_parent_fields_never_clash_they_are_joined(self) -> None:
        stored = _stored(types={"req": "requirement"}, asil={}, parent=["a", "b"], document=[], status={})
        assert _survey(_text(need("SWR-1", a=["S-1"], b=["S-2"])), stored)["clashes"] == []

    def test_a_value_answered_not_set_contradicts_nothing(self) -> None:
        answers = {"safety": {"NONE": "not set"}, "sys_level": {}}
        stored = _stored(types={"req": "requirement"}, asil=answers, parent=[], document=[], status={})
        assert _survey(_text(need("SWR-1", safety="NONE", sys_level="C")), stored)["clashes"] == []


class TestTheConsequencesAndTheLevels:
    def test_all_four_sentences_always(self) -> None:
        stored = _stored(types={"req": "requirement"}, asil={"asil": {}}, parent=[], document=[], status={})
        document = _survey(_text(need("SWR-1", asil="B")), stored)
        assert [entry["answer"] for entry in document["consequences"]] == ["asil", "parent", "document", "status"]

    def test_each_sentence_rests_on_a_construct_that_exists(self) -> None:
        rules = json.loads(
            (REPO_ROOT / "packages/tools/src/swcraft_tools/model_contract/binding.json").read_text(encoding="utf-8")
        )["rules"]
        for consequence in CONSEQUENCES.values():
            for construct in consequence.rests_on:
                if construct.startswith("rule:"):
                    assert construct in rules, construct
                else:
                    module, qualname = construct.split("::")
                    loaded = importlib.import_module(f"swcraft_tools.{module.removesuffix('.py')}")
                    assert callable(getattr(loaded, qualname)), construct

    def test_the_levels_are_the_standard_s_values_and_not_set(self) -> None:
        assert _survey(_text(need("SWR-1")))["levels"] == [*ASIL_VALUES, "not set"]


class TestTheSize:
    def test_the_survey_stays_within_its_caps_whatever_the_number_of_needs(self) -> None:
        """A count, not a time: the lists the survey holds do not grow with the needs of one key set."""

        def shape(count: int) -> list[int]:
            needs = [need(f"SWR-{index}", state=f"s{index % 80}", rev=str(index)) for index in range(count)]
            stored = _stored(types={"req": "requirement"}, asil={}, parent=[], document=[], status={"state": {}})
            document = _survey(_text(*needs), stored)
            lists = [len(document[name]) for name in ("types", "keys", "fields", "openQuestions", "clashes")]
            return lists + [len(entry["values"]) for entry in document["keys"]]

        small, large = shape(200), shape(5000)
        assert small == large
        assert max(large[5:]) == VALUE_CAP


def regenerate() -> None:
    """Rewrite the vectors under :data:`QUESTIONS`; ``--regenerate-fixtures`` calls it."""
    QUESTIONS.mkdir(parents=True, exist_ok=True)
    for path in QUESTIONS.glob("*.json"):
        path.unlink()
    for name in CASES:
        (QUESTIONS / name).write_text(_vector(name), encoding="utf-8", newline="\n")
        print(f"wrote {QUESTIONS / name}")
