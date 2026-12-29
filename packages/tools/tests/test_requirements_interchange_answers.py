"""The reader through the stored answers: what an answer reads, what is kept as delivered, what stays open.

Every case is a small synthetic document read through answers written out in the test, so each rule is stated
here once: the questions settled by exact name, the questions left open, the agreement rule over several answered
fields, the union of the parent fields with the link grammar per field, and the fields kept as delivered -- the
team's type, the status answer's fields and the ``context`` fields, nothing else.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from swcraft_tools.project import RequirementsImportAnswers, SourceAnswers
from swcraft_tools.requirements_interchange import (
    AnswersClash,
    InterchangeError,
    Need,
    QuestionsOpen,
    RemovedNeed,
    SelectedNeeds,
    SkippedNeed,
    answers_in_effect,
    parse_needs_text,
)

_NEED = "/versions/SRS-1/needs/SWR-1"


def _need(need_id: str = "SWR-1", **fields: Any) -> dict[str, Any]:
    return {"id": need_id, "title": f"Title of {need_id}", "content": f"Text of {need_id}.", "type": "req", **fields}


def _text(*needs: dict[str, Any], project: str | None = None, links: tuple[str, ...] = ()) -> str:
    version: dict[str, Any] = {"needs": {need["id"]: need for need in needs}}
    if links:
        version["needs_schema"] = {"properties": {key: {"field_type": "links"} for key in links}}
    document: dict[str, Any] = {"current_version": "SRS-1", "versions": {"SRS-1": version}}
    if project is not None:
        document["project"] = project
    return json.dumps(document)


def _answers(key: str = "needs", **answers: Any) -> RequirementsImportAnswers:
    """One source's answers: every question answered with none unless the test answers it."""
    given: dict[str, Any] = {"types": {"req": "requirement"}, "asil": {}, "parent": [], "document": [], "status": {}}
    return RequirementsImportAnswers(sources={key: SourceAnswers(**(given | answers))})


def _read(text: str, answers: RequirementsImportAnswers, file_name: str = "needs.json") -> SelectedNeeds:
    return parse_needs_text(text, answers, file_name=file_name)


def _one(text: str, answers: RequirementsImportAnswers) -> Need:
    (need,) = _read(text, answers).needs
    return need


def _questions(text: str, answers: RequirementsImportAnswers) -> list[tuple[str, str, str | None, tuple[Any, ...]]]:
    with pytest.raises(QuestionsOpen) as caught:
        _read(text, answers)
    return [(question.topic, question.reason, question.field, question.values) for question in caught.value.questions]


class TestSettledByExactName:
    """A key spelled as a question's field answers it; the ASIL levels need no answer; nothing else is guessed."""

    def test_each_key_of_the_exact_name_settles_its_question(self) -> None:
        text = _text(_need(asil="B", document="SRS", derived_from=["SG-1"], status="approved"))
        selected = _read(text, _answers(asil=None, parent=None, document=None, status={"status": {"approved": "kept"}}))
        assert selected.settled == ("asil", "parent", "document")
        assert selected.answers.asil == {"asil": {}}
        assert (selected.answers.parent, selected.answers.document) == (["derived_from"], ["document"])
        (need,) = selected.needs
        assert (need.asil, need.document, need.derived_from) == ("B", "SRS", ("SG-1",))

    @pytest.mark.parametrize("key", ["ASIL", "asil_level", "Status"])
    def test_a_key_of_another_spelling_is_asked_about(self, key: str) -> None:
        text = _text(_need(**{key: "B"}))
        kinds = [kind for kind, *_ in _questions(text, _answers(asil=None, status=None))]
        assert kinds == ["asil", "status"]

    def test_the_status_values_are_asked_although_the_field_is_settled(self) -> None:
        text = _text(_need(status="approved"), _need("SWR-2", status="approved"))
        assert _questions(text, _answers(status=None)) == [("status", "new value", "status", (("approved", 2),))]

    def test_an_asil_value_spelled_as_a_level_needs_no_answer_and_another_is_asked(self) -> None:
        text = _text(_need(asil="D(D)"), _need("SWR-2", asil="high"))
        assert _questions(text, _answers(asil=None)) == [("asil", "new value", "asil", (("high", 1),))]

    def test_a_key_another_answer_names_settles_nothing(self) -> None:
        text = _text(_need(document="SRS-1"))
        assert _questions(text, _answers(document=None, parent=["document"])) == [
            ("document", "first import", None, ())
        ]

    def test_a_key_empty_on_every_need_settles_nothing_and_the_question_stays_open(self) -> None:
        text = _text(_need(asil="", derived_from=[]), _need("SWR-2", asil=None, derived_from=[], document=""))
        assert _questions(text, _answers(asil=None, parent=None, document=None)) == [
            ("asil", "first import", None, ()),
            ("parent", "first import", None, ()),
            ("document", "first import", None, ()),
        ]

    def test_a_key_filled_on_one_need_settles_its_question(self) -> None:
        text = _text(_need(asil="", derived_from=[]), _need("SWR-2", asil="B", derived_from=["SWR-1"]))
        selected = _read(text, _answers(asil=None, parent=None))
        assert selected.settled == ("asil", "parent")
        assert (selected.answers.asil, selected.answers.parent) == ({"asil": {}}, ["derived_from"])
        assert [(need.asil, need.derived_from) for need in selected.needs] == [(None, ()), ("B", ("SWR-1",))]


class TestTheOpenQuestions:
    def test_a_first_import_asks_the_types_then_every_field_question(self) -> None:
        text = _text(_need(), _need("SWR-2", type="spec"))
        assert _questions(text, RequirementsImportAnswers()) == [
            ("types", "first import", None, (("req", 1), ("spec", 1))),
            ("asil", "first import", None, ()),
            ("parent", "first import", None, ()),
            ("document", "first import", None, ()),
            ("status", "first import", None, ()),
        ]

    def test_the_refusal_names_the_first_question_and_where_its_answer_goes(self) -> None:
        with pytest.raises(QuestionsOpen) as caught:
            _read(_text(_need(type="story")), _answers())
        assert (caught.value.pointer, caught.value.source) == (None, "needs")
        assert str(caught.value) == (
            "questions open, so nothing was imported: the types 'story' (1) have no answer: answer each "
            "'requirement' or 'not imported' under requirements_import.sources.needs.types"
        )
        assert caught.value.questions[0].reason == "new type"

    def test_an_answered_field_no_need_holds_is_asked_again(self) -> None:
        assert _questions(_text(_need()), _answers(asil={"safety": {}})) == [("asil", "field in no need", "safety", ())]

    def test_a_new_status_value_is_asked(self) -> None:
        text = _text(_need(state="approved"), _need("SWR-2", state="draft"))
        answers = _answers(status={"state": {"approved": "kept"}})
        assert _questions(text, answers) == [("status", "new value", "state", (("draft", 1),))]

    def test_context_is_never_a_question(self) -> None:
        need = _one(_text(_need(rationale="why")), _answers(context=["rationale", "absent"]))
        assert need.delivered["rationale"] == "why"

    def test_a_need_of_a_type_not_imported_answers_nothing(self) -> None:
        text = _text(_need(), _need("TC-1", type="test", verdict="passed", safety="E"))
        selected = _read(text, _answers(types={"req": "requirement", "test": "not imported"}))
        assert selected.in_file_order[1] == SkippedNeed("TC-1", "test")

    def test_a_file_of_another_project_belongs_to_no_source(self) -> None:
        with pytest.raises(QuestionsOpen) as caught:
            _read(_text(_need(), project="Other"), _answers("Brake", project="Brake"))
        assert [(question.topic, question.reason) for question in caught.value.questions] == [
            ("source", "another project")
        ]

    def test_a_file_without_a_project_is_recognised_by_the_source_recording_none_whatever_its_name(self) -> None:
        answers = _answers("brake-needs")
        assert _read(_text(_need()), answers, file_name="brake-needs.json").source == "brake-needs"
        assert _read(_text(_need()), answers, file_name="other.json").source == "brake-needs"

    def test_a_new_source_is_named_by_the_file_s_project_or_else_its_stem(self) -> None:
        empty = RequirementsImportAnswers()
        assert answers_in_effect(_text(_need()), empty, file_name="brake-needs.json").source == "brake-needs"
        assert answers_in_effect(_text(_need(), project="Brake"), empty, file_name="brake-needs.json").source == "Brake"

    def test_a_file_without_a_project_belongs_to_no_source_that_records_one(self) -> None:
        with pytest.raises(QuestionsOpen) as caught:
            _read(_text(_need()), _answers("Brake", project="Brake"))
        (question,) = caught.value.questions
        assert (question.topic, question.reason, question.field) == ("source", "another project", None)
        assert "the file names no project, which no source under requirements_import.sources records" in str(
            caught.value
        )

    def test_a_file_naming_a_project_belongs_to_no_source_that_records_none(self) -> None:
        with pytest.raises(QuestionsOpen) as caught:
            _read(_text(_need(), project="Brake"), _answers("brake-needs"))
        assert caught.value.questions[0].field == "Brake"
        assert "the file names the project 'Brake'" in str(caught.value)

    def test_a_project_is_recognised_whatever_the_file_is_called(self) -> None:
        answers = _answers("brake", project="Brake")
        assert _read(_text(_need(), project="Brake"), answers, file_name="any.json").source == "brake"


class TestTheAgreementRule:
    """The answered fields that are filled must agree once translated; there is no order of precedence."""

    def test_two_fields_that_mean_the_same_level_agree(self) -> None:
        answers = _answers(asil={"safety": {"SAFETY_B": "B"}, "sys_level": {}})
        need = _one(_text(_need(safety="SAFETY_B", sys_level="B")), answers)
        assert need.asil == "B"
        assert need.delivered == {"type": "req"}

    def test_a_value_answered_not_set_fills_nothing_and_contradicts_nothing(self) -> None:
        answers = _answers(asil={"safety": {"NONE": "not set"}, "sys_level": {}})
        assert _one(_text(_need(safety="NONE", sys_level="C")), answers).asil == "C"
        assert _one(_text(_need(safety="NONE", sys_level=None)), answers).asil is None

    def test_one_filled_field_counts(self) -> None:
        answers = _answers(asil={"safety": {}, "sys_level": {}})
        assert _one(_text(_need(safety=None, sys_level="A")), answers).asil == "A"

    def test_two_levels_that_differ_stop_the_reading(self) -> None:
        answers = _answers(asil={"safety": {"SAFETY_B": "B"}, "sys_level": {}})
        with pytest.raises(AnswersClash) as caught:
            _read(_text(_need(safety="SAFETY_B", sys_level="C")), answers)
        assert caught.value.pointer == f"{_NEED}/sys_level"
        assert caught.value.sentence == (
            "'safety' and 'sys_level', both named for asil, disagree: 'SAFETY_B' means 'B' and 'C' means 'C'"
        )

    def test_two_documents_that_differ_stop_the_reading(self) -> None:
        with pytest.raises(AnswersClash) as caught:
            _read(_text(_need(doc="SRS", docname="index")), _answers(document=["doc", "docname"]))
        assert caught.value.pointer == f"{_NEED}/docname"

    def test_a_status_kept_and_a_status_removing_stop_the_reading(self) -> None:
        answers = _answers(status={"state": {"open": "kept"}, "status": {"rejected": "removes"}})
        with pytest.raises(AnswersClash):
            _read(_text(_need(state="open", status="rejected")), answers)

    def test_a_status_answered_removes_removes_the_need(self) -> None:
        answers = _answers(status={"state": {"gone": "removes", "open": "kept"}})
        selected = _read(_text(_need(state="gone"), _need("SWR-2", state="open")), answers)
        assert selected.in_file_order[0] == RemovedNeed("SWR-1", "gone")
        assert selected.needs[0].delivered["state"] == "open"


class TestTheParentFields:
    """The parents are the union of the answered fields, the link grammar applied per field."""

    def test_the_union_is_in_the_answers_order_each_parent_once(self) -> None:
        text = _text(
            _need(parent=["SG-1.p1", 'SG-2[status=="approved"]'], refines=["SG-3", "SG-1"], extra="SG-4"),
            links=("parent",),
        )
        need = _one(text, _answers(parent=["refines", "parent", "extra"]))
        assert need.derived_from == ("SG-3", "SG-1", "SG-2", "SG-4")
        assert need.delivered == {"type": "req"}

    def test_a_parent_field_context_names_is_kept_raw_its_part_and_condition_included(self) -> None:
        text = _text(_need(parent=["SG-1.p1", 'SG-2[status=="approved"]']), links=("parent",))
        need = _one(text, _answers(parent=["parent"], context=["parent"]))
        assert need.derived_from == ("SG-1", "SG-2")
        assert need.delivered == {"type": "req", "parent": ["SG-1.p1", 'SG-2[status=="approved"]']}

    def test_a_field_not_labelled_links_is_taken_whole(self) -> None:
        text = _text(_need(parent=["SG-1.p1"], refines=["SG-2.p1"]), links=("parent",))
        need = _one(text, _answers(parent=["parent", "refines"]))
        assert need.derived_from == ("SG-1", "SG-2.p1")

    def test_a_parent_field_holding_neither_a_list_nor_a_string_is_refused(self) -> None:
        with pytest.raises(InterchangeError) as caught:
            _read(_text(_need(refines=7)), _answers(parent=["refines"]))
        assert (caught.value.pointer, caught.value.sentence) == (
            f"{_NEED}/refines",
            "must be a list of strings, a string or null",
        )


class TestWhatIsKeptAsDelivered:
    """The team's type, the status answer's fields and the ``context`` fields, raw; any other field is not kept."""

    def test_the_status_field_is_kept_raw_and_the_other_answered_fields_are_not(self) -> None:
        answers = _answers(asil={"safety": {"SAFETY_B": "B"}}, document=["doc"], status={"state": {"open": "kept"}})
        need = _one(_text(_need(safety="SAFETY_B", doc="SRS", state="open")), answers)
        assert (need.asil, need.document) == ("B", "SRS")
        assert need.delivered == {"type": "req", "state": "open"}

    def test_the_context_fields_are_kept_raw_an_answered_one_included(self) -> None:
        answers = _answers(asil={"safety": {"SAFETY_B": "B"}}, context=["safety", "priority"])
        need = _one(_text(_need(safety="SAFETY_B", priority="high", owner="me")), answers)
        assert need.delivered == {"type": "req", "safety": "SAFETY_B", "priority": "high"}

    def test_a_field_no_answer_names_is_not_kept(self) -> None:
        need = _one(_text(_need(priority="high", effort=3, reviewed=True, tags=["brake"])), _answers())
        assert need.delivered == {"type": "req"}

    def test_a_field_no_answer_names_is_not_read_whatever_its_value(self) -> None:
        need = _one(_text(_need(owner={"name": "me"}, matrix=[[1]], note="\ud800")), _answers())
        assert need.delivered == {"type": "req"}

    def test_the_names_swcraft_keeps_for_itself_are_kept_as_the_teams_when_named(self) -> None:
        need = _one(_text(_need(version=2, source="external", uuid="x")), _answers(context=["version", "source"]))
        assert need.delivered == {"type": "req", "version": 2, "source": "external"}

    def test_a_chosen_field_keeps_every_non_empty_value_its_declared_default_included(self) -> None:
        text = _text(_need(note="", owner=None, labels=[], collapse=False, layout=None, hide=True))
        context = ["note", "owner", "labels", "collapse", "layout", "hide"]
        assert _one(text, _answers(context=context)).delivered == {"type": "req", "collapse": False, "hide": True}

    @pytest.mark.parametrize("context", [pytest.param([], id="no-answer"), pytest.param(["docname"], id="context")])
    def test_docname_is_kept_only_when_an_answer_names_it(self, context: list[str]) -> None:
        need = _one(_text(_need(docname="index", lineno=12, parts={})), _answers(context=context))
        assert ("docname" in need.delivered) == bool(context)
        assert need.document is None
        assert "lineno" not in need.delivered and "parts" not in need.delivered

    def test_docname_answered_as_the_document_fills_the_document_only(self) -> None:
        need = _one(_text(_need(docname="index")), _answers(document=["docname"]))
        assert (need.document, need.delivered) == ("index", {"type": "req"})

    def test_a_mirror_and_the_builds_back_link_are_not_kept(self) -> None:
        text = _text(_need(verifies=["SWR-2"], verifies_back=["TC-1"], parent_needs=["SG-1"]))
        assert _one(text, _answers(context=["verifies"])).delivered == {"type": "req", "verifies": ["SWR-2"]}

    def test_revision_fills_the_revision_and_another_spelling_is_not_kept_unless_named(self) -> None:
        need = _one(_text(_need(revision="7", rev="2")), _answers())
        assert (need.revision, need.delivered) == ("7", {"type": "req"})
        assert _one(_text(_need(revision="7", rev="2")), _answers(context=["rev"])).delivered == {
            "type": "req",
            "rev": "2",
        }

    def test_a_field_the_status_and_context_both_name_is_kept_once(self) -> None:
        need = _one(_text(_need(state="open")), _answers(status={"state": {"open": "kept"}}, context=["state"]))
        assert need.delivered == {"type": "req", "state": "open"}
