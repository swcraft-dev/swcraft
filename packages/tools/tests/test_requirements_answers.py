"""The requirements import's answers: their meaning checks, the merge, the block's one writer and the AI's fields."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from repo_paths import REPO_ROOT
from swcraft_tools import requirements_answers
from swcraft_tools.cli import MANIFEST_UNKNOWN_KEY_RULE, main
from swcraft_tools.project import RequirementsImportAnswers, SourceAnswers
from swcraft_tools.requirements_answers import (
    BLOCK_KEY,
    HEADER,
    AnswersRefused,
    answer_problems,
    block_document,
    block_replaced,
    check_answers,
    check_source_key,
    context_fields,
    kept_fields,
    merge,
    parse_draft,
    render_block,
)
from swcraft_tools.schema import Requirement
from swcraft_tools.yaml_load import load_yaml_document
from swcraft_tools.yaml_text_edit import FormRefused

_SOURCE = {
    "project": "brake-requirements",
    "file": "brake-needs.json",
    "types": {"sysreq": "requirement", "swreq": "requirement", "test": "not imported"},
    "asil": {"safety": {"SAFETY_ASIL_B": "B", "SAFETY_NONE": "not set"}, "sys_level": {}},
    "parent": ["derives", "refines"],
    "document": ["docname"],
    "status": {"state": {"approved": "kept", "draft": "kept", "rejected": "removes"}},
    "context": ["rationale"],
}

_MANIFEST = (
    "name: p  # the project's label\n# The outputs, as the template writes them.\noutputs:\n  arxml: dist/model.arxml\n"
)


def _answers(**changes: Any) -> RequirementsImportAnswers:
    return RequirementsImportAnswers.model_validate({"sources": {"brake-requirements": {**_SOURCE, **changes}}})


def _paths(answers: RequirementsImportAnswers) -> list[tuple[str, ...]]:
    return [problem.path for problem in answer_problems(answers)]


_BASE = (BLOCK_KEY, "sources", "brake-requirements")


# ---------------------------------------------------------------------------
# The meaning checks
# ---------------------------------------------------------------------------


class TestTheMeaningChecks:
    def test_the_example_block_holds_no_meaning_error(self) -> None:
        assert answer_problems(_answers()) == []
        check_answers(_answers())

    def test_each_word_outside_its_answers_is_refused_naming_its_key_path(self) -> None:
        answers = _answers(
            types={"sysreq": "req"},
            asil={"safety": {"S_E": "E", "S_B": "B(D)"}},
            status={"state": {"approved": "keep"}},
        )

        assert _paths(answers) == [
            (*_BASE, "types", "sysreq"),
            (*_BASE, "asil", "safety", "S_E"),
            (*_BASE, "status", "state", "approved"),
        ]
        with pytest.raises(AnswersRefused) as info:
            check_answers(answers)
        assert len(info.value.problems) == 3
        assert str(info.value).splitlines()[0].startswith(".".join((*_BASE, "types", "sysreq")) + ": 'req'")

    def test_a_field_named_twice_in_one_answer_is_refused(self) -> None:
        answers = _answers(parent=["derives", "derives"], document=["doc", "doc"], context=["why", "why"])

        assert _paths(answers) == [(*_BASE, "parent"), (*_BASE, "document"), (*_BASE, "context")]

    @pytest.mark.parametrize(
        ("answer", "value"),
        [("parent", ["derives", "id"]), ("document", ["title"]), ("asil", {"type": {}}), ("status", {"content": {}})],
    )
    def test_an_identity_key_named_as_a_field_is_refused(self, answer: str, value: Any) -> None:
        assert _paths(_answers(**{answer: value})) == [(*_BASE, answer)]

    def test_an_identity_key_in_context_is_refused(self) -> None:
        assert _paths(_answers(context=["type"])) == [(*_BASE, "context")]

    @pytest.mark.parametrize(
        "changes",
        [
            {"parent": ["safety"]},
            {"document": ["derives"]},
            {"status": {"docname": {"x": "kept"}}},
            {"document": ["state"]},
        ],
        ids=["asil-and-parent", "parent-and-document", "document-and-status", "status-and-document"],
    )
    def test_a_field_for_two_of_the_four_questions_is_refused(self, changes: dict[str, Any]) -> None:
        problems = answer_problems(_answers(**changes))

        assert [problem.path for problem in problems] == [_BASE]
        assert "answers both" in problems[0].problem

    def test_a_context_field_also_named_by_another_answer_is_valid(self) -> None:
        assert answer_problems(_answers(context=["safety", "derives", "docname", "state", "rationale"])) == []

    def test_a_source_key_the_name_check_refuses_is_refused(self) -> None:
        answers = RequirementsImportAnswers.model_validate({"sources": {" brake": dict(_SOURCE)}})

        assert _paths(answers) == [(BLOCK_KEY, "sources", " brake")]

    @pytest.mark.parametrize(
        ("key", "refused"),
        [
            ("brake-requirements", False),
            ("Brake requirements (v2)", False),
            ("x" * 100, False),
            ("x" * 101, True),
            ("", True),
            (" brake", True),
            ("brake\t", True),
            ("bra\nke", True),
            ("bra\x07ke", True),
            ("bra\ud800ke", True),
        ],
    )
    def test_the_source_key_check(self, key: str, refused: bool) -> None:
        assert (check_source_key(key) is not None) is refused


# ---------------------------------------------------------------------------
# The merge
# ---------------------------------------------------------------------------


class TestTheMerge:
    def test_the_draft_answers_and_the_import_s_own_fields_are_the_source_s_fields(self) -> None:
        assert (*requirements_answers.WRITTEN_BY_THE_IMPORT, *requirements_answers.DRAFT_ANSWERS) == tuple(
            SourceAnswers.model_fields
        )

    def test_each_answer_the_draft_holds_replaces_the_stored_one_whole(self) -> None:
        stored = SourceAnswers.model_validate(_SOURCE)
        draft = SourceAnswers.model_validate({"asil": {"sys_level": {}}, "context": []})

        merged = merge(stored, draft)

        assert merged.asil == {"sys_level": {}}, "the stale field `safety` is gone, not deep-merged"
        assert merged.context == []
        assert merged.types == stored.types and merged.parent == stored.parent and merged.status == stored.status
        assert (merged.project, merged.file) == (stored.project, stored.file)
        assert stored.asil == _SOURCE["asil"], "the stored answers are not changed"

    def test_a_draft_over_no_stored_answers_is_the_draft(self) -> None:
        merged = merge(None, SourceAnswers.model_validate({"types": {"a": "requirement"}, "parent": []}))

        assert merged.types == {"a": "requirement"} and merged.parent == [] and merged.document is None

    def test_a_draft_holding_project_or_file_is_refused_naming_each(self) -> None:
        with pytest.raises(AnswersRefused) as info:
            merge(None, SourceAnswers.model_validate({"project": "other", "file": "x.json", "parent": []}))
        assert [problem.path for problem in info.value.problems] == [("project",), ("file",)]


class TestTheDraft:
    def test_a_draft_is_read_as_the_block_s_own_shape_and_sets_only_what_it_holds(self) -> None:
        draft = parse_draft(json.dumps({"types": {"req": "requirement"}, "parent": []}).encode("utf-8"))
        assert draft.model_fields_set == {"types", "parent"}
        assert merge(SourceAnswers.model_validate(_SOURCE), draft).status == _SOURCE["status"]

    def test_a_draft_is_utf8_whatever_the_locale_a_byte_order_mark_skipped(self) -> None:
        data = b"\xef\xbb\xbf" + json.dumps({"status": {"state": {"gepr\u00fcft": "kept"}}}).encode("utf-8")
        assert parse_draft(data).status == {"state": {"gepr\u00fcft": "kept"}}

    @pytest.mark.parametrize(
        ("data", "path", "start"),
        [
            (b"\xff", (), "not UTF-8 text"),
            (b"{", (), "not a JSON document"),
            (b'{"parent": [], "parent": []}', (), "not a JSON document (the key 'parent' appears twice"),
            (b'"types"', (), "must be a JSON object"),
            (b'{"sources": {}}', ("sources",), "is no answer; a draft holds only"),
            (b'{"asil": {"safety": {"B": 2}}}', ("asil", "safety", "B"), "Input should be a valid string"),
            (b'{"parent": "derives"}', ("parent",), "Input should be a valid list"),
        ],
    )
    def test_a_malformed_draft_is_refused_naming_its_key_path(
        self, data: bytes, path: tuple[str, ...], start: str
    ) -> None:
        with pytest.raises(AnswersRefused) as info:
            parse_draft(data)
        (problem,) = info.value.problems
        assert problem.path == path
        assert problem.problem.startswith(start)

    def test_a_problem_at_the_top_is_its_sentence_alone(self) -> None:
        with pytest.raises(AnswersRefused) as info:
            parse_draft(b"[]")
        assert str(info.value) == "must be a JSON object of one source's answers"


# ---------------------------------------------------------------------------
# The block's text and its writer
# ---------------------------------------------------------------------------


def _outside(text: str) -> str:
    """*text* with the block's lines cut out: what the writer must leave byte for byte."""
    lines = text.splitlines(keepends=True)
    start = next(index for index, line in enumerate(lines) if line.startswith(f"{BLOCK_KEY}:"))
    end = next(
        (index for index in range(start + 1, len(lines)) if lines[index][:1] not in (" ", "\n", "\r")), len(lines)
    )
    return "".join(lines[:start] + lines[end:])


class TestTheBlockText:
    def test_the_block_reads_back_as_its_document_and_the_document_as_the_answers(self) -> None:
        text = render_block(_answers())

        assert text.splitlines()[:2] == [f"{BLOCK_KEY}:", f"  {HEADER}"]
        assert load_yaml_document(text) == {BLOCK_KEY: block_document(_answers())}
        assert RequirementsImportAnswers.model_validate(block_document(_answers())) == _answers()

    def test_the_lists_are_one_line_and_the_answers_not_given_are_left_out(self) -> None:
        answers = RequirementsImportAnswers.model_validate({"sources": {"b": {"types": {}, "parent": []}}})

        lines = render_block(answers).splitlines()

        assert "      parent: []" in lines and "      types: {}" in lines and "      project: null" in lines
        assert not any(line.strip().startswith(("asil", "document", "status", "file")) for line in lines)

    def test_a_scalar_yaml_would_read_as_another_value_is_quoted(self) -> None:
        names = ["yes", "null", "1.0", "a, b", "x: y", "#x", " lead", "", "line\nbreak", "\u2028", "é"]
        answers = RequirementsImportAnswers.model_validate(
            {"sources": {"b": {"types": {name: "requirement" for name in names}, "context": names}}}
        )

        text = render_block(answers)

        assert RequirementsImportAnswers.model_validate(load_yaml_document(text)[BLOCK_KEY]) == answers
        assert all(line.startswith(" ") for line in text.splitlines()[1:]), "every scalar stays on its line"

    def test_the_sources_are_in_key_order(self) -> None:
        answers = RequirementsImportAnswers.model_validate({"sources": {"b": {}, "a": {}}})

        assert list(block_document(answers)["sources"]) == ["a", "b"]

    def test_a_source_added_to_a_written_block_gives_the_text_of_the_block_written_at_once(self) -> None:
        zeta, alpha = SourceAnswers(project="Zeta"), SourceAnswers(project="Alpha")
        first = block_replaced(_MANIFEST, RequirementsImportAnswers(sources={"zeta": zeta}))
        added = block_replaced(first, RequirementsImportAnswers(sources={"zeta": zeta, "alpha": alpha}))

        assert added == block_replaced(_MANIFEST, RequirementsImportAnswers(sources={"alpha": alpha, "zeta": zeta}))
        assert added.index("    alpha:") < added.index("    zeta:")

    def test_a_recorded_project_moved_rewrites_its_line_alone(self) -> None:
        before = block_replaced(_MANIFEST, _answers())
        moved = _answers()
        moved.sources["brake-requirements"].project = "Brake SW"

        after = block_replaced(before, moved)

        changed = [(old, new) for old, new in zip(before.splitlines(), after.splitlines(), strict=True) if old != new]
        assert changed == [("      project: brake-requirements", "      project: Brake SW")]


class TestTheWriter:
    def test_an_absent_block_is_appended_and_every_other_byte_stays(self) -> None:
        written = block_replaced(_MANIFEST, _answers())

        assert written == _MANIFEST + render_block(_answers())

    def test_a_manifest_without_a_final_newline_gets_one_before_the_block(self) -> None:
        written = block_replaced(_MANIFEST.rstrip("\n"), _answers())

        assert written == _MANIFEST + render_block(_answers())

    def test_a_second_write_changes_nothing_and_repeats_no_header(self) -> None:
        once = block_replaced(_MANIFEST, _answers())

        assert block_replaced(once, _answers()) == once
        assert once.count(HEADER) == 1

    def test_a_block_in_the_middle_is_replaced_and_the_next_key_keeps_its_leading_comment(self) -> None:
        text = (
            "name: p\n"
            f"{BLOCK_KEY}:\n  sources:\n    old:  # a comment inside the block\n      types: {{a: requirement}}\n"
            "# The outputs, as the template writes them.\n"
            "outputs:\n  arxml: dist/model.arxml\n"
        )

        written = block_replaced(text, _answers())

        assert _outside(written) == _outside(text)
        assert "# The outputs, as the template writes them.\noutputs:" in written
        assert "a comment inside the block" not in written
        assert load_yaml_document(written)[BLOCK_KEY] == block_document(_answers())

    def test_a_flow_style_block_is_replaced_whole(self) -> None:
        text = f"name: p\n{BLOCK_KEY}: {{sources: {{}}}}  # flow\noutputs:\n  arxml: a.arxml\n"

        written = block_replaced(text, _answers())

        assert written == "name: p\n" + render_block(_answers()) + "outputs:\n  arxml: a.arxml\n"

    def test_crlf_line_ends_are_kept_and_the_block_takes_them(self) -> None:
        text = f"name: p\r\n{BLOCK_KEY}:\r\n  sources: {{}}\r\nnext: 1\r\n"

        written = block_replaced(text, _answers())

        assert written.count("\r\n") == written.count("\n")
        assert written.replace("\r\n", "\n") == "name: p\n" + render_block(_answers()) + "next: 1\n"

    @pytest.mark.parametrize(
        ("text", "reason"),
        [
            ("\ufeffname: p\n", "byte-order mark"),
            ("name: p\n---\nother: 1\n", "document marker"),
            ("name: p\r\nother: 1\n", "mixed line ends"),
            (f"name: p\n{BLOCK_KEY}: {{}}\n{BLOCK_KEY}: {{}}\n", "twice"),
            (f"? name\n: p\n{BLOCK_KEY}: {{}}\n", "explicit"),
            (f"base: &answers {{sources: {{}}}}\n{BLOCK_KEY}: *answers\n", "alias"),
            (f"{BLOCK_KEY}: &answers\n  sources: {{}}\ncopy: *answers\n", "alias"),
            (f"{BLOCK_KEY}:\n  sources: &none {{}}\ncopy: *none\n", "anchor"),
            (f"names: &names [a]\n{BLOCK_KEY}:\n  sources:\n    b:\n      parent: *names\n", "anchor"),
            (f"{BLOCK_KEY}:\n  sources:\n    b:\n      types: {{}}\n      types: {{}}\n", "twice"),
            ("- a\n- list\n", "block mapping"),
        ],
        ids=[
            "bom",
            "document-marker",
            "mixed-line-ends",
            "duplicated-block",
            "explicit-key",
            "block-is-an-alias",
            "block-anchored-and-aliased",
            "anchor-in-block-aliased-outside",
            "alias-in-block-to-outside",
            "key-twice-inside-the-block",
            "not-a-mapping",
        ],
    )
    def test_a_manifest_the_edit_does_not_handle_is_refused(self, text: str, reason: str) -> None:
        with pytest.raises(FormRefused) as info:
            block_replaced(text, _answers())
        assert reason in str(info.value)

    @pytest.mark.parametrize(
        ("block", "path", "key"),
        [
            ("  sources:\n    b:\n      contxt: [rationale]\n", f"{BLOCK_KEY}.sources.b", "contxt"),
            ("  sources: {}\n  later: 1\n", BLOCK_KEY, "later"),
        ],
        ids=["in-a-source", "beside-sources"],
    )
    def test_a_key_no_answer_declares_is_refused_naming_it(self, block: str, path: str, key: str) -> None:
        with pytest.raises(FormRefused) as info:
            block_replaced(f"name: p\n{BLOCK_KEY}:\n{block}", _answers())
        assert f"'{path}' holds the key '{key}'" in str(info.value)

    def test_a_key_outside_the_block_is_left_to_check_model(self) -> None:
        written = block_replaced("name: p\nnot_a_setting: 1\n", _answers())
        assert written == "name: p\nnot_a_setting: 1\n" + render_block(_answers())

    def test_a_read_back_mismatch_refuses(self, monkeypatch) -> None:
        calls: list[RequirementsImportAnswers] = []

        def wrong(answers: RequirementsImportAnswers) -> str:
            calls.append(answers)
            return f"{BLOCK_KEY}:\n  sources: {{}}\n"

        monkeypatch.setattr(requirements_answers, "render_block", wrong)

        with pytest.raises(FormRefused) as info:
            block_replaced(_MANIFEST, _answers())
        assert calls, "the patched renderer was reached"
        assert "read back" in str(info.value)


# ---------------------------------------------------------------------------
# What the other commands make of the block
# ---------------------------------------------------------------------------


def _project_with(tmp_path: Path, block: str) -> Path:
    project = tmp_path / "project"
    shutil.copytree(REPO_ROOT / "examples" / "basic", project, ignore=shutil.ignore_patterns("dist", "views"))
    manifest = project / "swcraft.yaml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + block, encoding="utf-8", newline="\n")
    return manifest


def _run(manifest: Path, monkeypatch, capsys, *argv: str) -> tuple[int, str]:
    monkeypatch.setattr("sys.argv", ["swcraft", *argv, "--project", str(manifest)])
    code = 0
    try:
        main()
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    return code, capsys.readouterr().out


class TestTheOtherCommands:
    def test_a_misspelt_key_inside_the_block_is_check_model_s_unknown_key(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = _project_with(tmp_path, f"{BLOCK_KEY}:\n  sources:\n    brake:\n      parents: [derives]\n")

        code, out = _run(manifest, monkeypatch, capsys, "check-model", "--format", "json")

        assert code == 1
        (finding,) = [item for item in json.loads(out)["findings"] if item["rule"] == MANIFEST_UNKNOWN_KEY_RULE]
        assert finding["target"] == BLOCK_KEY
        assert finding["message"].startswith(f"The manifest's `{BLOCK_KEY}.sources.brake` carries the key 'parents'")
        assert finding["message"].endswith("the nearest declared key is 'parent'.")

    def test_a_block_with_meaning_errors_stops_neither_check_model_nor_generate_arxml(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        block = f"{BLOCK_KEY}:\n  sources:\n    ' brake':\n      types: {{sysreq: maybe}}\n      parent: [id, id]\n"
        manifest = _project_with(tmp_path, block)
        loaded = RequirementsImportAnswers.model_validate(load_yaml_document(block)[BLOCK_KEY])
        assert answer_problems(loaded), "the block does hold meaning errors"

        assert _run(manifest, monkeypatch, capsys, "check-model")[0] == 0
        assert _run(manifest, monkeypatch, capsys, "generate", "arxml")[0] == 0
        assert (manifest.parent / "dist" / "model.arxml").is_file()


# ---------------------------------------------------------------------------
# The fields handed to the AI
# ---------------------------------------------------------------------------


def _requirement(delivered: dict[str, Any], source: str | None = "brake-requirements") -> Requirement:
    return Requirement.model_validate(
        {
            "id": "SR_1",
            "title": "T",
            "description": "D",
            "version": 1,
            "source": "external",
            "delivered": delivered,
            "import_source": source,
        }
    )


_DELIVERED = {"type": "sysreq", "rationale": "Why", "safety": "SAFETY_ASIL_B", "derives": ["SR_0"], "rev": "4"}


class TestTheContextFields:
    def test_type_alone_without_a_context_answer(self) -> None:
        assert context_fields(_requirement(_DELIVERED), _answers(context=[])) == {"type": "sysreq"}

    def test_type_alone_for_a_requirement_without_a_source(self) -> None:
        assert context_fields(_requirement(_DELIVERED, source=None), _answers()) == {"type": "sysreq"}

    def test_type_alone_for_a_source_the_answers_do_not_hold(self) -> None:
        assert context_fields(_requirement(_DELIVERED, source="other"), _answers()) == {"type": "sysreq"}

    def test_the_chosen_fields_follow_type_in_the_answer_s_order(self) -> None:
        fields = context_fields(_requirement(_DELIVERED), _answers(context=["rev", "rationale"]))

        assert list(fields.items()) == [("type", "sysreq"), ("rev", "4"), ("rationale", "Why")]

    def test_a_chosen_field_the_requirement_lacks_is_left_out(self) -> None:
        fields = context_fields(_requirement(_DELIVERED), _answers(context=["reviewer", "rationale"]))

        assert list(fields) == ["type", "rationale"]

    def test_a_context_field_also_named_by_another_answer_comes_from_delivered(self) -> None:
        answers = _answers(context=["safety", "derives"])
        assert answer_problems(answers) == []

        fields = context_fields(_requirement(_DELIVERED), answers)

        assert fields == {"type": "sysreq", "safety": "SAFETY_ASIL_B", "derives": ["SR_0"]}

    def test_a_status_field_is_handed_over_only_when_context_names_it_too(self) -> None:
        delivered = {**_DELIVERED, "state": "approved"}
        assert "state" not in context_fields(_requirement(delivered), _answers(context=["rationale"]))
        assert context_fields(_requirement(delivered), _answers(context=["state"])) == {
            "type": "sysreq",
            "state": "approved",
        }

    def test_a_requirement_with_no_delivered_type_gets_only_its_chosen_fields(self) -> None:
        assert context_fields(_requirement({"rationale": "Why"}), _answers()) == {"rationale": "Why"}


def _source(answers: RequirementsImportAnswers) -> SourceAnswers:
    return answers.sources["brake-requirements"]


class TestTheKeptFieldsInTheirOrder:
    def test_type_then_the_context_fields_then_the_status_fields(self) -> None:
        delivered = {"state": "approved", "rev": "4", "type": "sysreq", "rationale": "Why"}
        fields = kept_fields(delivered, _source(_answers(context=["rev", "rationale"])))

        assert list(fields.items()) == [("type", "sysreq"), ("rev", "4"), ("rationale", "Why"), ("state", "approved")]

    def test_the_status_fields_follow_the_answer_s_order(self) -> None:
        delivered = {"type": "sysreq", "phase": "done", "state": "approved"}
        answers = _answers(context=[], status={"state": {"approved": "kept"}, "phase": {"done": "kept"}})

        assert list(kept_fields(delivered, _source(answers))) == ["type", "state", "phase"]

    def test_a_field_no_answer_names_any_more_comes_last_in_its_stored_order(self) -> None:
        delivered = {"type": "sysreq", "old": "x", "state": "approved", "older": 2}

        assert list(kept_fields(delivered, _source(_answers(context=[])))) == ["type", "state", "old", "older"]

    def test_without_its_source_s_answers_every_field_is_kept_in_its_stored_order(self) -> None:
        delivered = {"rev": "4", "type": "sysreq", "state": "approved"}

        assert list(kept_fields(delivered, None)) == ["type", "rev", "state"]
        assert kept_fields({}, _source(_answers())) == {}
