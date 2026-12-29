"""The declared Sphinx-Needs table and its loader (``sphinx_needs_format.py``).

The table is held to the lists the reader held before the names moved into it, recorded under
``fixtures/requirements-format-1/`` (that folder's README), so the move loses nothing. The split of
``NeedsCoreFields`` by who writes a key is held to literals read from Sphinx-Needs 9.2.0's ``data.py`` (each
entry's ``allow_default`` and ``schema.default``), written out here and never derived from the table.
"""

from __future__ import annotations

import ast
import json
from importlib.resources import files as resource_files
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from repo_paths import REPO_ROOT
from swcraft_tools import sphinx_needs_format
from swcraft_tools.requirements_interchange import NeedsDocument, NeedsVersion
from swcraft_tools.sphinx_needs_format import FORMAT_RESOURCE, SPHINX_NEEDS, SphinxNeedsFormat

#: The format-1 record's bookkeeping file.
BOOKKEEPING_RECORD = (
    REPO_ROOT / "packages" / "tools" / "tests" / "fixtures" / "requirements-format-1" / "bookkeeping.json"
)
RECORDED = json.loads(BOOKKEEPING_RECORD.read_text(encoding="utf-8"))
SHIPPED = (resource_files("swcraft_tools") / FORMAT_RESOURCE).read_text(encoding="utf-8")


def _table() -> dict[str, Any]:
    return json.loads(SHIPPED)


#: ``data.py``'s ``NeedsCoreFields`` entries with ``allow_default: True``, in the source's order.
AUTHOR_KEYS_IN_THE_SOURCE = (
    "status",
    "tags",
    "collapse",
    "hide",
    "layout",
    "style",
    "template",
    "pre_template",
    "post_template",
    "constraints",
)

#: ``data.py``'s ``NeedsCoreFields`` entries without ``allow_default``, less ``id``, ``title``, ``type`` and
#: ``content``, in the source's order.
BUILD_KEYS_IN_THE_SOURCE = (
    "docname, lineno, lineno_content, arch, is_import, is_external, external_url, external_css, type_name, "
    "type_prefix, type_color, type_style, is_modified, modifications, is_need, is_part, parts, id_parent, "
    "id_complete, jinja_content, pre_content, post_content, has_dead_links, has_forbidden_dead_links, "
    "constraints_results, constraints_passed, constraints_error, doctype, sections, section_name, signature, "
    "parent_need"
).split(", ")

#: The keys of the other groups the import does not keep: the back-link of ``parent_need``, and the GitHub service's
#: keys, which 8.x and 9.0 write as null on every need.
NOT_KEPT_BESIDE_THE_BUILD = (
    "parent_needs",
    "url",
    "user",
    "avatar",
    "service",
    "created_at",
    "updated_at",
    "closed_at",
    "query",
    "specific",
    "max_amount",
    "max_content_lines",
    "id_prefix",
)

#: The three ``NeedsCoreFields`` entries the reader reads itself, beside the body key.
READ_BY_THE_READER = ["id", "title", "type"]


def _group_of(table: dict[str, Any], written_by: str) -> dict[str, Any]:
    return next(group for group in table["bookkeeping"] if group.get("written_by") == written_by)


def _refusal(table: dict[str, Any]) -> str:
    with pytest.raises(ValidationError) as caught:
        SphinxNeedsFormat.model_validate_json(json.dumps(table))
    return str(caught.value)


class TestTheTableHoldsTheRecordedLists:
    def test_the_groups_after_the_split_are_the_recorded_ones(self) -> None:
        recorded = {group["group"]: group["keys"] for group in RECORDED["SPHINX_NEEDS_BOOKKEEPING_KEYS"]}
        declared = {group.group: list(group.keys) for group in SPHINX_NEEDS.bookkeeping}
        assert list(recorded)[0] == "NeedsCoreFields"
        assert list(declared)[3:] == list(recorded)[1:]
        assert {name: declared[name] for name in list(recorded)[1:]} == dict(list(recorded.items())[1:])

    def test_every_key_of_the_old_group_is_in_exactly_one_new_group(self) -> None:
        old = next(group["keys"] for group in RECORDED["SPHINX_NEEDS_BOOKKEEPING_KEYS"])
        body = SPHINX_NEEDS.body_key
        assert body in old
        new_groups = [list(group.keys) for group in SPHINX_NEEDS.bookkeeping[:3]]
        for key in old:
            holding = [keys for keys in new_groups if key in keys]
            assert len(holding) == (0 if key == body else 1), key
        assert sorted(key for keys in new_groups for key in keys) == sorted(key for key in old if key != body)


class TestTheSplitIsTheSource:
    def test_the_author_s_options_are_the_allow_default_entries(self) -> None:
        assert SPHINX_NEEDS.author_keys == AUTHOR_KEYS_IN_THE_SOURCE

    def test_the_build_s_keys_are_every_other_entry_less_the_four_the_reader_reads(self) -> None:
        assert list(SPHINX_NEEDS.build_keys) == BUILD_KEYS_IN_THE_SOURCE
        assert len(BUILD_KEYS_IN_THE_SOURCE) == 32

    def test_the_reader_s_own_keys_are_the_identity_and_the_title(self) -> None:
        assert list(SPHINX_NEEDS.bookkeeping[0].keys) == READ_BY_THE_READER
        assert SPHINX_NEEDS.bookkeeping[0].written_by is None
        assert len(READ_BY_THE_READER) + len(AUTHOR_KEYS_IN_THE_SOURCE) + len(BUILD_KEYS_IN_THE_SOURCE) + 1 == 46

    def test_docname_alone_is_offered_as_a_document(self) -> None:
        assert SPHINX_NEEDS.offered_as_document == ("docname",)
        assert all(not group.offered_as_document for group in SPHINX_NEEDS.bookkeeping if group.written_by != "build")

    def test_type_name_names_the_type(self) -> None:
        """``data.py``'s ``type_name``, the build's key that names a need's type for display."""
        assert SPHINX_NEEDS.type_name_key == "type_name"
        assert SPHINX_NEEDS.type_name_key in BUILD_KEYS_IN_THE_SOURCE

    def test_the_keys_not_kept_are_the_build_s_then_the_back_link_and_the_github_service_keys(self) -> None:
        assert SPHINX_NEEDS.not_kept_keys == (*BUILD_KEYS_IN_THE_SOURCE, *NOT_KEPT_BESIDE_THE_BUILD)

    def test_links_and_the_needgantt_extras_are_kept(self) -> None:
        for key in ("links", "duration", "completion"):
            assert key in SPHINX_NEEDS.bookkeeping_keys and key not in SPHINX_NEEDS.not_kept_keys, key

    def test_each_group_cites_the_source_it_was_read_from(self) -> None:
        sources = [group.source for group in SPHINX_NEEDS.bookkeeping[:3]]
        assert all(source.startswith("data.py, NeedsCoreFields") for source in sources)
        assert "allow_default: True" in sources[1]
        assert "FieldSchemaTypes" in sources[1]
        assert "offered as a document" in sources[2]

    def test_the_identity_keys_are_the_mapping_s_forbidden_identity(self) -> None:
        identity = {SPHINX_NEEDS.identity_keys.id, SPHINX_NEEDS.identity_keys.type}
        assert identity == set(RECORDED["mapping_forbidden_reasons"]) - set(RECORDED["reader_refused_need_keys"])

    def test_the_backlink_suffix_is_the_recorded_one_and_the_schema_s(self) -> None:
        assert SPHINX_NEEDS.backlink_suffix == RECORDED["mapping_backlink_suffix"]
        assert RECORDED["schema_need_pattern_properties"] == [f"{SPHINX_NEEDS.backlink_suffix}$"]

    def test_the_body_key_is_one_the_schema_requires(self) -> None:
        assert SPHINX_NEEDS.body_key in RECORDED["schema_need_required"]
        assert SPHINX_NEEDS.body_key == RECORDED["default_mapping"]["fields"]["description"]

    def test_the_envelope_keys_are_the_reader_s_models(self) -> None:
        assert list(SPHINX_NEEDS.envelope.document_keys) == list(NeedsDocument.model_fields)
        assert list(SPHINX_NEEDS.envelope.version_keys) == list(NeedsVersion.model_fields)

    def test_the_release_is_in_the_file_s_name(self) -> None:
        assert FORMAT_RESOURCE == f"sphinx_needs_{SPHINX_NEEDS.release.replace('.', '_')}.json"


class TestTheModelRefuses:
    def test_an_unknown_key_at_the_top(self) -> None:
        assert "extra_forbidden" in _refusal({**_table(), "needs_extra_links": []})

    def test_an_unknown_key_in_a_group(self) -> None:
        table = _table()
        table["bookkeeping"][0]["comment"] = "?"
        assert "extra_forbidden" in _refusal(table)

    def test_a_missing_key(self) -> None:
        table = _table()
        del table["link_grammar"]["condition_close"]
        assert "missing" in _refusal(table)

    def test_the_body_key_among_the_bookkeeping_keys(self) -> None:
        table = _table()
        table["bookkeeping"][0]["keys"].append(table["body_key"])
        assert "no bookkeeping key" in _refusal(table)

    def test_a_bookkeeping_key_listed_twice(self) -> None:
        table = _table()
        table["bookkeeping"][4]["keys"].append(table["bookkeeping"][3]["keys"][0])
        assert "listed twice" in _refusal(table)

    def test_a_key_in_the_author_s_group_and_in_the_build_s(self) -> None:
        table = _table()
        _group_of(table, "build")["keys"].append("status")
        assert "sits in two groups: status" in _refusal(table)

    @pytest.mark.parametrize("key", READ_BY_THE_READER)
    def test_a_key_the_reader_reads_itself_moved_into_the_build_s_group(self, key: str) -> None:
        table = _table()
        table["bookkeeping"][0]["keys"].remove(key)
        _group_of(table, "build")["keys"].append(key)
        assert f"'{key}' is read by the reader itself" in _refusal(table)

    def test_a_group_declaring_defaults_is_refused(self) -> None:
        table = _table()
        _group_of(table, "author")["defaults"] = dict.fromkeys(_group_of(table, "author")["keys"])
        assert "defaults" in _refusal(table)

    def test_a_document_offered_outside_the_build_s_group(self) -> None:
        table = _table()
        _group_of(table, "author")["offered_as_document"] = ["status"]
        assert "only a key of the build's group is offered as a document" in _refusal(table)

    def test_a_document_offered_that_is_none_of_the_group_s_keys(self) -> None:
        table = _table()
        _group_of(table, "build")["offered_as_document"] = ["document"]
        assert "'document', offered as a document, is not one of its keys" in _refusal(table)

    def test_a_key_naming_the_type_outside_the_build_s_group(self) -> None:
        table = _table()
        _group_of(table, "author")["names_the_type"] = "status"
        assert "only a key of the build's group names the type" in _refusal(table)

    def test_a_key_naming_the_type_that_is_none_of_the_group_s_keys(self) -> None:
        table = _table()
        _group_of(table, "build")["names_the_type"] = "kind_name"
        assert "'kind_name', naming the type, is not one of its keys" in _refusal(table)

    @pytest.mark.parametrize("writer", ["author", "build"])
    def test_a_second_group_written_by_the_same_hand(self, writer: str) -> None:
        table = _table()
        table["bookkeeping"][-1].pop("not_kept", None)
        table["bookkeeping"][-1]["written_by"] = writer
        assert f"2 groups are written by the {writer}" in _refusal(table)

    def test_an_identity_key_that_is_no_bookkeeping_key(self) -> None:
        table = _table()
        table["identity_keys"]["type"] = "kind"
        assert "'kind' is not one of the bookkeeping keys" in _refusal(table)

    @pytest.mark.parametrize(
        ("role", "level"),
        [
            ("current_version", "document"),
            ("versions", "document"),
            ("project", "document"),
            ("needs", "version"),
            ("needs_amount", "version"),
        ],
    )
    def test_an_envelope_role_that_is_none_of_its_keys(self, role: str, level: str) -> None:
        table = _table()
        table["envelope"][role] = "count"
        assert f"'count' is not one of the {level} keys" in _refusal(table)

    def test_a_split_group_naming_a_key_not_kept(self) -> None:
        table = _table()
        _group_of(table, "author")["not_kept"] = ["status"]
        assert "a split group of NeedsCoreFields names no key as not kept" in _refusal(table)

    def test_a_key_not_kept_that_is_none_of_the_group_s_keys(self) -> None:
        table = _table()
        table["bookkeeping"][-1]["not_kept"].append("docname")
        assert "'docname', not kept, is not one of its keys" in _refusal(table)

    def test_a_written_key_that_is_no_bookkeeping_key(self) -> None:
        table = _table()
        table["written_keys"]["tags"] = "labels"
        assert "'labels' is not one of the bookkeeping keys" in _refusal(table)


def test_the_shipped_table_is_package_data_beside_the_loader() -> None:
    assert Path(sphinx_needs_format.__file__).with_name(FORMAT_RESOURCE).is_file()
    assert SphinxNeedsFormat.model_validate_json(SHIPPED) == SPHINX_NEEDS


def test_the_loader_imports_nothing_of_swcraft_tools() -> None:
    tree = ast.parse(Path(sphinx_needs_format.__file__).read_text(encoding="utf-8"))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert not {name for name in imported if name.split(".")[0] == "swcraft_tools"}
