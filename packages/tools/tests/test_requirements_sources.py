"""Which source a needs file is, the name a new source is offered, and the ids the model holds per source."""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest
from model_files import make_empty_model_root
from swcraft_tools.model_state import ModelRootNotFoundError
from swcraft_tools.project import RequirementsImportAnswers, SourceAnswers
from swcraft_tools.requirements_answers import SOURCE_KEY_LIMIT, check_source_key
from swcraft_tools.requirements_sources import (
    Placing,
    Recognition,
    SourceAnswer,
    SourceAnswerRefused,
    proposed_name,
    read_requirements_layer,
    recognise,
)


def _block(**projects: str | None) -> RequirementsImportAnswers:
    """A block whose sources are the keyword names, each recording the project given."""
    return RequirementsImportAnswers(sources={key: SourceAnswers(project=project) for key, project in projects.items()})


def _recognise(
    project: str | None,
    file_ids: set[str],
    block: RequirementsImportAnswers,
    held: dict[str, set[str]] | None = None,
    file_name: str = "needs.json",
    answer: SourceAnswer | None = None,
) -> Recognition:
    held_ids = {key: frozenset(ids) for key, ids in (held or {}).items()}
    return recognise(project, frozenset(file_ids), block, Placing(held_ids, answer), file_name=file_name)


def _placed(recognition: Recognition) -> tuple[str | None, str | None, str | None]:
    return recognition.key, recognition.by, recognition.reason


class TestRecognise:
    def test_the_one_source_holding_a_file_id_is_the_file_s_source_and_nothing_is_asked(self) -> None:
        block = _block(sys="Brake", sw="Brake")
        held = {"sys": {"SYS-1", "SYS-2"}, "sw": {"SW-1"}}
        assert _placed(_recognise("Brake", {"SYS-2", "SYS-9"}, block, held)) == ("sys", "shared ids", None)

    def test_two_sources_of_the_project_holding_none_of_the_file_s_ids_leave_the_question_open(self) -> None:
        block = _block(sys="Brake", sw="Brake")
        held = {"sys": {"SYS-1"}, "sw": {"SW-1"}}
        assert _placed(_recognise("Brake", {"X-1"}, block, held)) == (None, None, "no shared id")

    def test_a_file_of_a_known_project_holding_none_of_its_source_s_ids_is_not_taken_for_a_new_version(self) -> None:
        block = _block(brake="Brake")
        assert _placed(_recognise("Brake", {"OTHER-1"}, block, {"brake": {"SYS-1"}})) == (None, None, "no shared id")

    def test_two_sources_both_sharing_ids_with_the_file_leave_the_question_open(self) -> None:
        block = _block(sys="Brake", sw="Brake")
        held = {"sys": {"SYS-1"}, "sw": {"SW-1"}}
        assert _placed(_recognise("Brake", {"SYS-1", "SW-1"}, block, held)) == (None, None, "several sources")

    def test_an_empty_source_beside_one_sharing_ids_never_captures_the_file(self) -> None:
        block = _block(empty="Brake", full="Brake")
        held = {"full": {"SYS-1"}}
        assert _placed(_recognise("Brake", {"SYS-1"}, block, held)) == ("full", "shared ids", None)

    def test_the_one_source_of_the_project_holding_nothing_is_recognised_weakly(self) -> None:
        block = _block(brake="Brake", steering="Steering")
        held = {"steering": {"STR-1"}}
        assert _placed(_recognise("Brake", {"SYS-1"}, block, held)) == ("brake", "empty source", None)

    def test_an_empty_source_never_captures_a_file_another_source_shares_ids_with(self) -> None:
        block = _block(brake="Brake", steering="Steering")
        held = {"steering": {"STR-1"}}
        assert _placed(_recognise("Brake", {"STR-1"}, block, held)) == (None, None, "no shared id")

    def test_two_empty_sources_of_the_project_leave_the_question_open(self) -> None:
        block = _block(one="Brake", two="Brake")
        assert _placed(_recognise("Brake", {"SYS-1"}, block)) == (None, None, "no shared id")

    def test_a_file_without_a_project_is_recognised_by_its_shared_ids_among_the_sources_recording_none(self) -> None:
        block = _block(first=None, second=None, named="Brake")
        held = {"first": {"A-1"}, "second": {"B-1"}, "named": {"C-1"}}
        assert _placed(_recognise(None, {"B-1", "C-1"}, block, held)) == ("second", "shared ids", None)
        assert _placed(_recognise(None, {"C-1"}, block, held)) == (None, None, "no shared id")
        assert _placed(_recognise(None, {"A-1", "B-1"}, block, held)) == (None, None, "several sources")

    def test_a_file_whose_project_no_source_records_leaves_the_question_open(self) -> None:
        block = _block(brake="Brake")
        held = {"brake": {"SYS-1"}}
        assert _placed(_recognise("Steering", {"SYS-1"}, block, held)) == (None, None, "another project")
        assert _placed(_recognise(None, {"SYS-1"}, block, held)) == (None, None, "another project")

    def test_the_first_file_of_an_empty_block_is_its_first_source_with_no_question(self) -> None:
        empty = RequirementsImportAnswers()
        assert _placed(_recognise("Brake", {"SYS-1"}, empty)) == ("Brake", "first source", None)
        assert _placed(_recognise(None, {"SYS-1"}, empty, file_name="brake.json")) == ("brake", "first source", None)

    @pytest.mark.parametrize("project", [" Brake", "Brake\x07", "", "B" * (SOURCE_KEY_LIMIT + 1)])
    def test_a_project_the_name_check_refuses_opens_the_question_with_a_name_that_passes(self, project: str) -> None:
        recognition = _recognise(project, {"SYS-1"}, RequirementsImportAnswers(), file_name="brake-needs.json")
        assert _placed(recognition) == (None, None, "unusable project")
        assert recognition.proposed == "brake-needs"

    def test_a_requirement_held_under_no_key_of_the_block_recognises_nothing(self) -> None:
        block = _block(brake="Brake")
        held = {"deleted": {"SYS-1"}}
        assert _placed(_recognise("Brake", {"SYS-1"}, block, held)) == ("brake", "empty source", None)


_NEW_VERSION = "new version"
_NEW_SOURCE = "new source"


def _answered(kind: str, name: str, project: str | None, file_ids: set[str], **held: set[str]) -> Recognition:
    """The file placed by the answer *kind* naming *name*, into a block of ``brake`` (Brake) and ``steering``."""
    block = _block(brake="Brake", steering="Steering")
    return _recognise(project, file_ids, block, held, answer=SourceAnswer(kind, name))  # type: ignore[arg-type]


class TestTheSourceAnswer:
    def test_a_new_version_of_a_known_source_answers_an_open_question(self) -> None:
        placed = _answered(_NEW_VERSION, "brake", "Brake", {"X-1"}, brake={"SYS-1"})
        assert _placed(placed) == ("brake", _NEW_VERSION, None)

    def test_a_new_source_answers_an_open_question_under_the_name_it_gives(self) -> None:
        placed = _answered(_NEW_SOURCE, "brake-sw", "Brake", {"X-1"}, brake={"SYS-1"})
        assert _placed(placed) == ("brake-sw", _NEW_SOURCE, None)

    def test_a_new_version_of_a_source_of_another_project_is_accepted(self) -> None:
        placed = _answered(_NEW_VERSION, "steering", "Brake", {"X-1"}, brake={"SYS-1"})
        assert _placed(placed) == ("steering", _NEW_VERSION, None)

    @pytest.mark.parametrize(("kind", "name"), [(_NEW_VERSION, "brake"), (_NEW_SOURCE, "brake-sw")])
    def test_either_answer_decides_a_weak_recognition(self, kind: str, name: str) -> None:
        block = _block(brake="Brake", steering="Steering")
        held = {"steering": {"STR-1"}}
        assert _placed(_recognise("Brake", {"SYS-1"}, block, held)) == ("brake", "empty source", None)
        assert _placed(_answered(kind, name, "Brake", {"SYS-1"}, **held)) == (name, kind, None)

    def test_a_new_version_naming_the_source_the_shared_ids_recognise_is_accepted(self) -> None:
        placed = _answered(_NEW_VERSION, "brake", "Brake", {"SYS-1", "X-1"}, brake={"SYS-1"})
        assert _placed(placed) == ("brake", _NEW_VERSION, None)

    def test_a_new_version_of_an_unknown_source_is_refused_listing_the_known_ones(self) -> None:
        with pytest.raises(SourceAnswerRefused) as refused:
            _answered(_NEW_VERSION, "brakes", "Brake", {"X-1"})
        assert str(refused.value) == (
            "--as-source 'brakes': no source of swcraft.yaml has that name; the known sources are 'brake', 'steering'"
        )

    def test_a_new_version_into_an_empty_block_is_refused(self) -> None:
        with pytest.raises(SourceAnswerRefused, match="none is known yet: answer --new-source$"):
            _recognise("Brake", {"X-1"}, RequirementsImportAnswers(), answer=SourceAnswer("new version", "Brake"))

    def test_a_new_version_of_another_source_than_the_one_the_shared_ids_recognise_is_refused_naming_both(
        self,
    ) -> None:
        with pytest.raises(SourceAnswerRefused) as refused:
            _answered(_NEW_VERSION, "steering", "Brake", {"SYS-1", "SYS-2"}, brake={"SYS-1", "SYS-2"})
        assert str(refused.value) == (
            "--as-source 'steering': the file shares 2 ids with the source 'brake', so it is a new version of "
            "'brake', not of 'steering'"
        )

    def test_a_new_source_beside_a_recognised_file_is_refused(self) -> None:
        with pytest.raises(SourceAnswerRefused) as refused:
            _answered(_NEW_SOURCE, "brake-sw", "Brake", {"SYS-1"}, brake={"SYS-1"})
        assert str(refused.value) == (
            "--new-source 'brake-sw': the file shares 1 id with the source 'brake', so it is a new version of it, "
            "whose ids no second source can hold: answer --as-source 'brake'"
        )

    def test_a_new_source_under_a_taken_name_is_refused(self) -> None:
        with pytest.raises(SourceAnswerRefused) as refused:
            _answered(_NEW_SOURCE, "steering", "Brake", {"X-1"}, brake={"SYS-1"})
        assert str(refused.value) == (
            "--new-source 'steering': a source of that name is known already; for a new version of it, "
            "answer --as-source 'steering'"
        )

    def test_a_new_source_the_name_check_refuses_is_refused_with_its_rule(self) -> None:
        with pytest.raises(SourceAnswerRefused, match="^--new-source: the source key starts or ends with white space$"):
            _answered(_NEW_SOURCE, " brake-sw", "Brake", {"X-1"})

    def test_a_new_source_names_the_first_source_of_an_empty_block_and_a_project_that_cannot(self) -> None:
        empty = RequirementsImportAnswers()
        answer = SourceAnswer("new source", "brake")
        assert _placed(_recognise("Brake", {"X-1"}, empty, answer=answer)) == ("brake", _NEW_SOURCE, None)
        assert _placed(_recognise(" Brake", {"X-1"}, empty, answer=answer)) == ("brake", _NEW_SOURCE, None)


class TestProposedName:
    def test_the_file_s_project_when_it_passes_and_is_free(self) -> None:
        assert proposed_name("Brake", "needs.json", frozenset()) == "Brake"

    def test_the_file_s_stem_when_the_project_is_taken_then_a_suffix_until_free(self) -> None:
        assert proposed_name("Brake", "brake-sw.json", frozenset({"Brake"})) == "brake-sw"
        assert proposed_name("Brake", "Brake.json", frozenset({"Brake"})) == "Brake-2"
        assert proposed_name(None, "brake.json", frozenset({"brake", "brake-2"})) == "brake-3"

    def test_a_control_character_becomes_a_hyphen_and_white_space_is_stripped(self) -> None:
        assert proposed_name(None, " brake\tsw\x01 .json", frozenset()) == "brake-sw-"
        assert proposed_name("Brake\x07", "  sys reqs  .json", frozenset()) == "sys reqs"

    def test_the_name_is_cut_so_the_suffix_fits_the_limit(self) -> None:
        stem = "s" * (SOURCE_KEY_LIMIT + 20)
        first = proposed_name(None, f"{stem}.json", frozenset())
        assert first == "s" * SOURCE_KEY_LIMIT
        second = proposed_name(None, f"{stem}.json", frozenset({first}))
        assert (len(second), second[-2:]) == (SOURCE_KEY_LIMIT, "-2")

    def test_a_file_name_that_leaves_nothing_is_offered_source_2_then_on(self) -> None:
        assert proposed_name(None, "   .json", frozenset()) == "source-2"
        assert proposed_name("", "\u2028 .json", frozenset({"source-2"})) == "source-3"

    def test_every_proposed_name_passes_the_name_check(self) -> None:
        projects = [None, "", " x", "Brake", "Brake\x00", "a" * 150, "\ud800"]
        stems = ["", "   ", "\x01\x02", " brake ", "b" * 99, "b" * 100, "c" * 140, "x\u2028", "\udcff", "-"]
        taken_sets = [frozenset(), frozenset({"Brake", "brake", "source-2"}), frozenset({"b" * 99, "b" * 98 + "-2"})]
        for project, stem, taken in itertools.product(projects, stems, taken_sets):
            name = proposed_name(project, f"{stem}.json", taken)
            assert check_source_key(name) is None, (project, stem, name)
            assert name not in taken


def _requirement(requirement_id: str, source: str, import_source: str | None = None) -> str:
    lines = [f"id: {requirement_id}", f"title: Title of {requirement_id}", f"description: Text of {requirement_id}."]
    lines += ["version: 1", f"source: {source}"]
    return "\n".join([*lines, *([f"import_source: {import_source}"] if import_source else [])]) + "\n"


class TestTheIdsEachSourceHolds:
    def test_the_ids_of_the_model_s_requirements_grouped_by_their_import_source(self, tmp_path: Path) -> None:
        root = make_empty_model_root(tmp_path)
        files = {
            "SYS-1": _requirement("SYS-1", "external", "sys"),
            "SYS-2": _requirement("SYS-2", "external", "sys"),
            "SW-1": _requirement("SW-1", "external", "sw"),
            "OLD-1": _requirement("OLD-1", "external"),
            "ARCH-1": _requirement("ARCH-1", "architecture"),
        }
        (root / "requirements").mkdir(exist_ok=True)
        for requirement_id, text in files.items():
            (root / "requirements" / f"{requirement_id}.yaml").write_text(text, encoding="utf-8", newline="\n")
        assert read_requirements_layer(root).by_source() == {
            "sys": frozenset({"SYS-1", "SYS-2"}),
            "sw": frozenset({"SW-1"}),
        }

    def test_a_missing_model_root_is_refused_naming_it(self, tmp_path: Path) -> None:
        with pytest.raises(ModelRootNotFoundError):
            read_requirements_layer(tmp_path / "absent")


@pytest.mark.parametrize(
    ("key", "by", "reason"),
    [
        ("sys", None, None),
        ("sys", "shared ids", "several sources"),
        (None, "shared ids", None),
        (None, None, None),
        (None, "first source", "no shared id"),
    ],
)
def test_a_recognition_is_either_placed_or_open(key: str | None, by: str | None, reason: str | None) -> None:
    with pytest.raises(ValueError, match="placed"):
        Recognition(key, by, reason, "proposed")  # type: ignore[arg-type]
