"""The links store: the stem, the link fingerprint, the two files' readers and schemas, the writer and git.

Every negative file is a valid one changed in **one** place. The schemas beside the reader are held to the same
files: each accepts every positive file, refuses every schema-level negative and **accepts** the reader-only ones,
which the reader alone refuses.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from importlib.resources import files as resource_files
from pathlib import Path
from typing import Any, get_args

import pytest
from cli_runner import run_swcraft
from jsonschema import Draft202012Validator
from link_store_support import P_FLOW, PUMP, TASK, write_approvals, write_proposals
from model_builders import answer_own_names
from model_files import write_project_manifest
from project_support import files_of, init_project
from scratch_git import git
from swcraft_tools import exclusive_create, requirement_links
from swcraft_tools.model_state import load_model_state
from swcraft_tools.project import SwcraftProject, require_project
from swcraft_tools.requirement_links import (
    DEAD_LOCK_SECONDS,
    TAKEOVER_SUFFIX,
    ApprovalsFile,
    ProposalsFile,
    StemCollisionError,
    StoreFileError,
    StoreWriteRefusal,
    approval_slot,
    approvals_bytes,
    document_stem,
    link_fingerprint,
    lock_name,
    parse_approvals,
    parse_proposals,
    proposals_bytes,
    read_approvals,
    read_proposals,
    stems_by_document,
)
from swcraft_tools.schema import Requirement
from swcraft_tools.trace_address import LAYER_OF_KIND
from trace_models import CYCLE_REQUIREMENTS, cycle_model, cycle_need, cycle_needs, write_project

DIGEST = "sha256:" + "a" * 64
OTHER_DIGEST = "sha256:" + "b" * 64
CORE = {"kind": "core", "owner": None, "name": "Core0"}


TOKEN = "a" * 32
OTHER_TOKEN = "b" * 32


def _proposals(document: str | None = "Spec") -> dict[str, Any]:
    """A valid proposals file: a group, no element, an unclear one, a requirement in two groups, both parts."""
    return {
        "kind": "requirement-link-proposals",
        "formatVersion": 1,
        "document": document,
        "proposals": [
            {
                "requirement": "R-1",
                "version": 1,
                "fingerprint": DIGEST,
                "context": DIGEST,
                "by": "ai",
                "group": {"target": PUMP, "reason": "the pump delivers it", "topic": "Flow delivery"},
            },
            {
                "requirement": "R-2",
                "version": 2,
                "fingerprint": DIGEST,
                "by": "ai",
                "group": {"target": None, "reason": "a heading"},
            },
            {
                "requirement": "R-3",
                "version": 1,
                "fingerprint": DIGEST,
                "by": "ai",
                "unclear": [{"target": P_FLOW, "reason": "the flow"}, {"target": TASK, "reason": "the cycle"}],
            },
            {
                "requirement": "R-6",
                "version": 1,
                "fingerprint": DIGEST,
                "context": DIGEST,
                "by": "ai",
                "group": {"target": PUMP, "reason": "the pump stores it"},
            },
            {
                "requirement": "R-6",
                "version": 1,
                "fingerprint": DIGEST,
                "context": DIGEST,
                "by": "ai",
                "group": {"target": TASK, "reason": "the cycle shows it", "topic": "Display"},
            },
        ],
        "parts": [
            {
                "token": OTHER_TOKEN,
                "requirements": ["R-1", "R-2", "R-6"],
                "client": "Some Client",
                "model": "unknown",
            }
        ],
        "openPart": {
            "token": TOKEN,
            "requirements": [
                {"requirement": "R-4", "version": 1, "fingerprint": DIGEST, "context": DIGEST},
                {"requirement": "R-5", "version": 3, "fingerprint": DIGEST},
            ],
        },
    }


def _approvals(document: str | None = "Spec") -> dict[str, Any]:
    """A valid approvals file: applied, stale, unmarked, *no element*, three links of one requirement.

    R-6's links: its own element, one moved and one taken away.
    """
    return {
        "kind": "requirement-link-approvals",
        "formatVersion": 1,
        "document": document,
        "approvals": [
            {
                "requirement": "R-1",
                "version": 1,
                "fingerprint": DIGEST,
                "target": PUMP,
                "proposedBy": "ai",
                "applied": True,
            },
            {
                "requirement": "R-2",
                "version": 2,
                "fingerprint": DIGEST,
                "target": P_FLOW,
                "proposedBy": "person",
                "stale": "changed since you approved it",
            },
            {
                "requirement": "R-3",
                "version": 1,
                "fingerprint": DIGEST,
                "target": TASK,
                "proposedBy": "ai",
            },
            {"requirement": "R-4", "version": 1, "fingerprint": DIGEST, "target": None, "proposedBy": "person"},
            {"requirement": "R-6", "version": 1, "fingerprint": DIGEST, "target": PUMP, "proposedBy": "ai"},
            {
                "requirement": "R-6",
                "version": 1,
                "fingerprint": DIGEST,
                "target": TASK,
                "instead": P_FLOW,
                "proposedBy": "person",
            },
            {
                "requirement": "R-6",
                "version": 1,
                "fingerprint": DIGEST,
                "target": None,
                "instead": CORE,
                "proposedBy": "person",
            },
        ],
    }


def _validator(resource: str) -> Draft202012Validator:
    schema = json.loads((resource_files("swcraft_tools") / resource).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _bytes(document: dict[str, Any]) -> bytes:
    return json.dumps(document, indent=2).encode("utf-8")


def _set(*path: Any, value: Any) -> Callable[[dict[str, Any]], None]:
    def edit(document: dict[str, Any]) -> None:
        node: Any = document
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value

    return edit


def _drop(*path: Any) -> Callable[[dict[str, Any]], None]:
    def edit(document: dict[str, Any]) -> None:
        node: Any = document
        for key in path[:-1]:
            node = node[key]
        del node[path[-1]]

    return edit


def _edited(document: dict[str, Any], edit: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    changed = copy.deepcopy(document)
    edit(changed)
    return changed


def _project(tmp_path: Path) -> SwcraftProject:
    return require_project(str(write_project_manifest(tmp_path / "project")))


# ---------------------------------------------------------------------------
# The stem
# ---------------------------------------------------------------------------


class TestTheStem:
    @pytest.mark.parametrize(
        ("document", "text"),
        [
            ("Brake Spec", "brake-spec"),
            ("  ECU / Brake: Spec (v2)!", "ecu-brake-spec-v2"),
            ("Bremsen-Lastenheft Ä", "bremsen-lastenheft"),
            ("Προδιαγραφή", "document"),
            ("x" * 47 + "/yz" + "q" * 10, "x" * 47),
            ("a" * 60, "a" * 48),
        ],
    )
    def test_the_cleaned_value_and_the_digits(self, document: str, text: str) -> None:
        stem = document_stem(document)
        cleaned, digits = stem.rsplit("-", 1)
        assert cleaned == text
        assert digits == hashlib.sha256(document.encode("utf-8")).hexdigest()[:8]

    def test_no_document(self) -> None:
        assert document_stem(None) == "no-document"

    def test_two_values_that_clean_alike_get_two_stems(self) -> None:
        stems = stems_by_document(["Brake Spec", "brake-spec", "BRAKE SPEC", None])
        assert len(set(stems.values())) == 4
        assert {stem.rsplit("-", 1)[0] for document, stem in stems.items() if document} == {"brake-spec"}

    def test_a_collision_is_refused_naming_both_values(self) -> None:
        # Two values that clean alike and share the first 8 hex digits of their SHA-256, found by a search.
        first, second = "Spec,?/=,A", "Spec?;;=+A"
        assert document_stem(first) == document_stem(second) == "spec-a-03bcf571"
        with pytest.raises(StemCollisionError) as refused:
            stems_by_document([first, "Other", first, second])
        assert refused.value.documents == (first, second)
        assert f"'{first}'" in str(refused.value) and f"'{second}'" in str(refused.value)

    def test_the_stem_is_stable(self) -> None:
        assert document_stem("Brake Spec") == document_stem("Brake Spec")
        assert document_stem("Brake Spec") != document_stem("Brake Spec ")


# ---------------------------------------------------------------------------
# The link fingerprint
# ---------------------------------------------------------------------------

_BASE = {
    "id": "R-1",
    "title": "Torque",
    "description": "The controller limits the torque.",
    "version": 2,
    "source": "external",
    "asil": "B",
    "derived_from": ["SG-1@1"],
    "document": "Spec",
    "baseline": "B1",
    "revision": "r1",
}


class TestTheLinkFingerprint:
    def test_a_fixed_requirement_keeps_its_value(self) -> None:
        assert link_fingerprint(Requirement.model_validate(_BASE)) == FIXED_FINGERPRINT

    @pytest.mark.parametrize(
        "change",
        [
            {"baseline": "B2"},
            {"baseline": None},
            {"revision": "r9"},
            {"document": "Other"},
            {"source": "architecture"},
            {"stub": True},
        ],
    )
    def test_it_ignores_the_provenance(self, change: dict[str, Any]) -> None:
        moved = Requirement.model_validate({**_BASE, **change})
        assert link_fingerprint(moved) == FIXED_FINGERPRINT

    @pytest.mark.parametrize(
        "change",
        [
            {"version": 3},
            {"title": "Torque limit"},
            {"description": "The controller limits the torque at once."},
            {"asil": "C"},
            {"asil": None},
            {"req_type": "spec"},
            {"derived_from": ["SG-2@1"]},
            {"derived_from": ["SG-1@1", "SG-2@1"]},
            {"derived_from": ["swc:SG-1"]},
            {"derived_from": []},
        ],
    )
    def test_it_moves_with_what_a_person_reads(self, change: dict[str, Any]) -> None:
        assert link_fingerprint(Requirement.model_validate({**_BASE, **change})) != FIXED_FINGERPRINT

    @pytest.mark.parametrize(
        "parents",
        [["SG-1@2"], ["SG-1"], ["SG-1@1", "SG-1@3"]],
    )
    def test_a_parent_version_alone_moves_nothing(self, parents: list[str]) -> None:
        # The import's own rule: a child's version moves when its set of parents changes, not a parent's version.
        assert link_fingerprint(Requirement.model_validate({**_BASE, "derived_from": parents})) == FIXED_FINGERPRINT

    def test_the_order_of_the_parents_moves_nothing(self) -> None:
        def fingerprint(parents: list[str]) -> str:
            return link_fingerprint(Requirement.model_validate({**_BASE, "derived_from": parents}))

        assert fingerprint(["SG-2@1", "swc:Brake", "SG-1@1"]) == fingerprint(["SG-1@4", "SG-2", "swc:Brake"])

    def test_a_reimport_with_only_a_new_baseline_leaves_every_approval_current(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        manifest = write_project(cycle_model(), tmp_path / "project")
        source = tmp_path / "needs.json"
        needs = cycle_needs(*(cycle_need(row[0]) for row in CYCLE_REQUIREMENTS))
        source.write_text(json.dumps(needs), encoding="utf-8", newline="\n")
        answer_own_names(manifest, source)
        argv = [
            "import",
            "requirements",
            "--source",
            str(source),
            "--project",
            str(manifest),
        ]
        assert run_swcraft(argv, monkeypatch, capsys)[0] == 0

        project = require_project(str(manifest))
        before = {
            requirement.id: requirement for requirement in load_model_state(project.resolved_model_root)["requirements"]
        }
        approvals = ApprovalsFile.model_validate(
            {
                "kind": "requirement-link-approvals",
                "formatVersion": 1,
                "document": None,
                "approvals": [
                    {
                        "requirement": identifier,
                        "version": requirement.version,
                        "fingerprint": link_fingerprint(requirement),
                        "target": PUMP,
                        "proposedBy": "person",
                    }
                    for identifier, requirement in before.items()
                ],
            }
        )
        write_approvals(project, approvals, None)

        assert run_swcraft([*argv, "--baseline", "Baseline-2"], monkeypatch, capsys)[0] == 0

        after = {
            requirement.id: requirement for requirement in load_model_state(project.resolved_model_root)["requirements"]
        }
        assert {requirement.baseline for requirement in after.values()} == {"Baseline-2"}
        stored = read_approvals(project, "no-document")
        assert stored is not None and len(stored.content.approvals) == len(CYCLE_REQUIREMENTS)
        for approval in stored.content.approvals:
            assert (approval.version, approval.fingerprint) == (
                after[approval.requirement].version,
                link_fingerprint(after[approval.requirement]),
            )


FIXED_FINGERPRINT = "sha256:594c5e64dbdb2b08c24e6235f937587943c97d36694b60d13daf472aece8c1f2"


# ---------------------------------------------------------------------------
# The readers and the schemas
# ---------------------------------------------------------------------------

P0 = ("proposals", 0)
P2 = ("proposals", 2)
#: R-6's second group.
P4 = ("proposals", 4)
A0 = ("approvals", 0)
A3 = ("approvals", 3)
#: R-6's moved link and its link taken away.
A5 = ("approvals", 5)
A6 = ("approvals", 6)

#: An unclear proposal of R-6, from its part.
R6_UNCLEAR = {
    "requirement": "R-6",
    "version": 1,
    "fingerprint": DIGEST,
    "context": DIGEST,
    "by": "ai",
    "unclear": [{"target": PUMP, "reason": "the pump"}, {"target": TASK, "reason": "the cycle"}],
}

#: Refused by the proposals schema and the reader alike: (name, edit, pointer).
PROPOSALS_SCHEMA_NEGATIVES: list[tuple[str, Callable[[dict[str, Any]], None], str]] = [
    ("a key outside the format", _set("extra", value=1), "/extra"),
    ("a key outside the format, in a proposal", _set(*P0, "note", value="x"), "/proposals/0/note"),
    (
        "a key outside the format, in an address",
        _set(*P0, "group", "target", "x", value=1),
        "/proposals/0/group/target/x",
    ),
    ("formatVersion 2", _set("formatVersion", value=2), "/formatVersion"),
    ("formatVersion true", _set("formatVersion", value=True), "/formatVersion"),
    ("another kind", _set("kind", value="requirement-link-approvals"), "/kind"),
    ("an empty document", _set("document", value=""), "/document"),
    ("no document key", _drop("document"), "/document"),
    ("a version of 0", _set(*P0, "version", value=0), "/proposals/0/version"),
    ("a version as text", _set(*P0, "version", value="1"), "/proposals/0/version"),
    ("a boolean version", _set(*P0, "version", value=True), "/proposals/0/version"),
    ("a fingerprint that is no digest", _set(*P0, "fingerprint", value="abc"), "/proposals/0/fingerprint"),
    ("by a person", _set(*P0, "by", value="person"), "/proposals/0/by"),
    ("neither group nor unclear", _drop(*P0, "group"), "/proposals/0"),
    ("both group and unclear", _set(*P0, "unclear", value=[{"target": PUMP, "reason": "a"}] * 2), "/proposals/0"),
    ("a null group", _set(*P0, "group", value=None), "/proposals/0"),
    ("an empty reason", _set(*P0, "group", "reason", value=""), "/proposals/0/group/reason"),
    ("a topic of 61 characters", _set(*P0, "group", "topic", value="t" * 61), "/proposals/0/group/topic"),
    ("an empty topic", _set(*P0, "group", "topic", value=""), "/proposals/0/group/topic"),
    ("a topic of two lines", _set(*P0, "group", "topic", value="Flow\ndelivery"), "/proposals/0/group/topic"),
    ("a topic with a control", _set(*P0, "group", "topic", value="Flow\x85"), "/proposals/0/group/topic"),
    ("a null topic", _set(*P0, "group", "topic", value=None), "/proposals/0/group"),
    ("a null context", _set(*P0, "context", value=None), "/proposals/0"),
    ("a context that is no digest", _set(*P0, "context", value="abc"), "/proposals/0/context"),
    (
        "an open part's null context",
        _set("openPart", "requirements", 0, "context", value=None),
        "/openPart/requirements/0",
    ),
    ("one unclear candidate", _set(*P2, "unclear", value=[{"target": PUMP, "reason": "a"}]), "/proposals/2/unclear"),
    (
        "four unclear candidates",
        _set(*P2, "unclear", value=[{"target": target, "reason": "a"} for target in (PUMP, P_FLOW, TASK, CORE)]),
        "/proposals/2/unclear",
    ),
    ("an empty requirement", _set(*P0, "requirement", value=""), "/proposals/0/requirement"),
    ("no element among unclear", _set(*P2, "unclear", 0, "target", value=None), "/proposals/2/unclear/0/target"),
    (
        "a port without its owner",
        _set(*P0, "group", "target", value={**P_FLOW, "owner": None}),
        "/proposals/0/group/target",
    ),
    ("a component with an owner", _set(*P0, "group", "target", "owner", value="X"), "/proposals/0/group/target"),
    (
        "a kind outside the vocabulary",
        _set(*P0, "group", "target", "kind", value="connector"),
        "/proposals/0/group/target/kind",
    ),
    ("a part without its token", _drop("parts", 0, "token"), "/parts/0/token"),
    ("a token that is no 32 hex digits", _set("parts", 0, "token", value="abc"), "/parts/0/token"),
    ("a part of no requirement", _set("parts", 0, "requirements", value=[]), "/parts/0/requirements"),
    ("a part without its client key", _drop("parts", 0, "client"), "/parts/0/client"),
    ("an empty model statement", _set("parts", 0, "model", value=""), "/parts/0/model"),
    ("a model statement of 101 characters", _set("parts", 0, "model", value="m" * 101), "/parts/0/model"),
    ("an open part of no requirement", _set("openPart", "requirements", value=[]), "/openPart/requirements"),
    (
        "an open requirement without its fingerprint",
        _drop("openPart", "requirements", 0, "fingerprint"),
        "/openPart/requirements/0/fingerprint",
    ),
    ("an open part that is no object", _set("openPart", value=[]), "/openPart"),
    ("no openPart key", _drop("openPart"), "/openPart"),
    # Keys this format does not hold, from stores no release wrote: refused at their pointer, never converted.
    ("a controls key", _set("controls", value=[]), "/controls"),
    ("an open part with its controls", _set("openPart", "controls", value=[]), "/openPart/controls"),
    ("a proposal's check", _set(*P0, "check", value=OTHER_TOKEN), "/proposals/0/check"),
    ("a part's hand-in time", _set("parts", 0, "at", value="2026-12-27T09:15:00Z"), "/parts/0/at"),
]

#: The proposals reader's alone: the schema accepts them.
PROPOSALS_READER_ONLY: list[tuple[str, Callable[[dict[str, Any]], None], str]] = [
    ("no element beside an element", _set("proposals", 1, "requirement", value="R-1"), "/proposals/1/group/target"),
    ("an element beside no element", _set("proposals", 3, "group", "target", value=None), "/proposals/4/group/target"),
    ("an element twice for a requirement", _set(*P4, "group", "target", value=PUMP), "/proposals/4/group/target"),
    ("a group beside an unclear", _set(*P2, "requirement", value="R-6"), "/proposals/3/group"),
    ("an unclear beside a group", _set(*P4, value=R6_UNCLEAR), "/proposals/4/unclear"),
    ("another version beside a group", _set(*P4, "version", value=2), "/proposals/4/version"),
    ("another fingerprint beside a group", _set(*P4, "fingerprint", value=OTHER_DIGEST), "/proposals/4/fingerprint"),
    ("another context beside a group", _drop(*P4, "context"), "/proposals/4/context"),
    ("one unclear element twice", _set(*P2, "unclear", 1, "target", value=P_FLOW), "/proposals/2/unclear/1/target"),
    ("a version written with a fraction", _set(*P0, "version", value=1.0), "/proposals/0/version"),
    ("the open part's token on a handed part", _set("openPart", "token", value=OTHER_TOKEN), "/openPart/token"),
    (
        "an open part holding a requirement twice",
        _set("openPart", "requirements", 1, "requirement", value="R-4"),
        "/openPart/requirements/1/requirement",
    ),
]

#: Refused by the approvals schema and the reader alike: (name, edit, pointer).
APPROVALS_SCHEMA_NEGATIVES: list[tuple[str, Callable[[dict[str, Any]], None], str]] = [
    ("a key outside the format", _set("extra", value=1), "/extra"),
    ("a key outside the format, in an approval", _set(*A0, "note", value="x"), "/approvals/0/note"),
    ("formatVersion 2", _set("formatVersion", value=2), "/formatVersion"),
    ("another kind", _set("kind", value="requirement-link-proposals"), "/kind"),
    ("no target key", _drop(*A0, "target"), "/approvals/0/target"),
    ("no fingerprint", _drop(*A0, "fingerprint"), "/approvals/0/fingerprint"),
    ("a fingerprint that is no digest", _set(*A0, "fingerprint", value="abc"), "/approvals/0/fingerprint"),
    ("a version of 0", _set(*A0, "version", value=0), "/approvals/0/version"),
    ("an empty requirement", _set(*A0, "requirement", value=""), "/approvals/0/requirement"),
    ("proposed by another", _set(*A0, "proposedBy", value="search"), "/approvals/0/proposedBy"),
    ("applied false", _set(*A0, "applied", value=False), "/approvals/0/applied"),
    ("applied 1", _set(*A0, "applied", value=1), "/approvals/0/applied"),
    ("applied null", _set(*A0, "applied", value=None), "/approvals/0"),
    ("an empty stale reason", _set("approvals", 1, "stale", value=""), "/approvals/1/stale"),
    ("applied and stale", _set(*A0, "stale", value="gone"), "/approvals/0"),
    ("applied on no element", _set(*A3, "applied", value=True), "/approvals/3"),
    ("stale on no element", _set(*A3, "stale", value="gone"), "/approvals/3"),
    (
        "a runnable without its owner",
        _set(*A0, "target", value={"kind": "runnable", "owner": None, "name": "Run"}),
        "/approvals/0/target",
    ),
    ("approvals not an array", _set("approvals", value={}), "/approvals"),
    ("a null instead", _set(*A5, "instead", value=None), "/approvals/5"),
    ("an instead that is no address", _set(*A5, "instead", value="swc:Pump"), "/approvals/5/instead"),
    ("applied on a link taken away", _set(*A6, "applied", value=True), "/approvals/6"),
    ("stale on a link taken away", _set(*A6, "stale", value="gone"), "/approvals/6"),
    # Keys this format does not hold, from stores no release wrote: refused at their pointer, never converted.
    ("an approvals file's shown", _set("shown", value=["R-5"]), "/shown"),
    ("an approval's kept", _set(*A0, "kept", value=True), "/approvals/0/kept"),
]

#: The approvals reader's alone: the schema accepts them.
APPROVALS_READER_ONLY: list[tuple[str, Callable[[dict[str, Any]], None], str]] = [
    ("one element approved twice", _set(*A5, "target", value=PUMP), "/approvals/5/target"),
    ("one link decided twice", _set(*A6, "instead", value=P_FLOW), "/approvals/6/instead"),
    ("a link approved and moved", _set("approvals", 4, "target", value=P_FLOW), "/approvals/5/instead"),
    ("an instead naming its target", _set(*A5, "instead", value=TASK), "/approvals/5/instead"),
    ("no element alone beside another", _drop(*A6, "instead"), "/approvals/6/target"),
    ("another beside no element alone", _set(*A3, "requirement", value="R-6"), "/approvals/4/requirement"),
    ("a version written with a fraction", _set(*A0, "version", value=1.0), "/approvals/0/version"),
]

FILES = {
    "proposals": (_proposals, parse_proposals, "requirement_link_proposals.schema.json"),
    "approvals": (_approvals, parse_approvals, "requirement_link_approvals.schema.json"),
}

SCHEMA_CASES = [("proposals", *case) for case in PROPOSALS_SCHEMA_NEGATIVES] + [
    ("approvals", *case) for case in APPROVALS_SCHEMA_NEGATIVES
]
READER_CASES = [("proposals", *case) for case in PROPOSALS_READER_ONLY] + [
    ("approvals", *case) for case in APPROVALS_READER_ONLY
]


def _refusal(kind: str, data: bytes) -> StoreFileError:
    with pytest.raises(StoreFileError) as caught:
        FILES[kind][1](data, f"requirement-links/x.{kind}.json")
    return caught.value


class TestTheReaders:
    @pytest.mark.parametrize("kind", sorted(FILES))
    def test_a_valid_file_is_read_and_accepted_by_its_schema(self, kind: str) -> None:
        build, parse, resource = FILES[kind]
        for document in (build(), build(None)):
            parse(_bytes(document), "f")
            assert list(_validator(resource).iter_errors(document)) == []

    @pytest.mark.parametrize(
        ("kind", "name", "edit", "pointer"), SCHEMA_CASES, ids=[f"{case[0]}: {case[1]}" for case in SCHEMA_CASES]
    )
    def test_a_schema_level_negative(self, kind: str, name: str, edit: Any, pointer: str) -> None:
        build, _, resource = FILES[kind]
        document = _edited(build(), edit)
        assert _refusal(kind, _bytes(document)).pointer == pointer
        assert list(_validator(resource).iter_errors(document)), f"the schema accepts {name}"

    @pytest.mark.parametrize(
        ("kind", "name", "edit", "pointer"), READER_CASES, ids=[f"{case[0]}: {case[1]}" for case in READER_CASES]
    )
    def test_a_reader_only_negative(self, kind: str, name: str, edit: Any, pointer: str) -> None:
        build, _, resource = FILES[kind]
        document = _edited(build(), edit)
        assert _refusal(kind, _bytes(document)).pointer == pointer
        assert list(_validator(resource).iter_errors(document)) == [], f"the schema refuses {name}"

    @pytest.mark.parametrize("kind", sorted(FILES))
    def test_a_repeated_key_is_reader_only(self, kind: str) -> None:
        build, _, resource = FILES[kind]
        text = _bytes(build()).decode("utf-8").replace('"formatVersion": 1,', '"formatVersion": 1, "formatVersion": 1,')
        refusal = _refusal(kind, text.encode("utf-8"))
        assert (refusal.pointer, refusal.sentence) == ("/formatVersion", "the key appears twice in one object")
        assert list(_validator(resource).iter_errors(json.loads(text))) == []

    @pytest.mark.parametrize("data", [b"\xff", b"NaN", b"[]", b"{"])
    def test_bytes_that_are_no_json_object_are_refused_at_the_top(self, data: bytes) -> None:
        for kind in FILES:
            assert _refusal(kind, data).pointer == ""

    def test_a_refusal_names_the_file_as_given(self) -> None:
        refusal = _refusal("approvals", _bytes(_edited(_approvals(), _set("extra", value=1))))
        assert str(refusal).startswith("requirement-links/x.approvals.json: /extra: ")

    def test_a_file_whose_document_has_another_stem_is_refused(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        store = requirement_links.ensure_store(project)
        (store / f"{document_stem('Spec')}.approvals.json").write_bytes(_bytes(_approvals("Other")))
        with pytest.raises(StoreFileError) as refused:
            read_approvals(project, document_stem("Spec"))
        assert refused.value.pointer == "/document"
        assert refused.value.file == f"requirement-links/{document_stem('Spec')}.approvals.json"

    @pytest.mark.parametrize(
        ("kind", "edit", "pointer"),
        [
            ("proposals", _set(*P0, "check", value=OTHER_TOKEN), "/proposals/0/check"),
            ("proposals", _set("parts", 0, "at", value="2026-12-27T09:15:00Z"), "/parts/0/at"),
            ("approvals", _set("shown", value=["R-5"]), "/shown"),
            ("approvals", _set(*A0, "kept", value=True), "/approvals/0/kept"),
        ],
        ids=["check", "at", "shown", "kept"],
    )
    def test_a_field_this_format_does_not_hold_is_refused_as_any_unknown_key(
        self, kind: str, edit: Any, pointer: str
    ) -> None:
        unknown = _refusal(kind, _bytes(_edited(FILES[kind][0](), _set("extra", value=1))))
        refusal = _refusal(kind, _bytes(_edited(FILES[kind][0](), edit)))
        assert (refusal.pointer, refusal.sentence) == (pointer, unknown.sentence)

    def test_a_requirement_in_two_groups_and_of_three_links_is_read(self) -> None:
        proposals = parse_proposals(_bytes(_proposals()), "f")
        groups = [proposal.group for proposal in proposals.proposals if proposal.requirement == "R-6"]
        assert [group.target.model_dump() for group in groups if group and group.target] == [PUMP, TASK]
        approvals = parse_approvals(_bytes(_approvals()), "f")
        links = [approval for approval in approvals.approvals if approval.requirement == "R-6"]
        assert [(approval.target and approval.target.model_dump()) for approval in links] == [PUMP, TASK, None]
        assert [slot.model_dump() for slot in map(approval_slot, links) if slot] == [PUMP, P_FLOW, CORE]
        assert approval_slot(approvals.approvals[3]) is None

    def test_an_absent_file_reads_as_no_content(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        assert read_proposals(project, "no-document") is None
        assert read_approvals(project, "no-document") is None


class TestTheSchemas:
    @pytest.mark.parametrize("resource", sorted(file[2] for file in FILES.values()))
    def test_it_is_package_data_beside_the_reader(self, resource: str) -> None:
        assert (resource_files("swcraft_tools") / resource).is_file()
        assert Path(requirement_links.__file__).with_name(resource).is_file()

    @pytest.mark.parametrize("resource", sorted(file[2] for file in FILES.values()))
    def test_it_is_closed(self, resource: str) -> None:
        def walk(node: Any) -> None:
            if isinstance(node, dict):
                if node.get("type") == "object":
                    assert node.get("additionalProperties") is False, node
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(_validator(resource).schema)

    @pytest.mark.parametrize("resource", sorted(file[2] for file in FILES.values()))
    def test_the_address_kinds_are_the_kept_leafs(self, resource: str) -> None:
        """A kind the leaf adds is a kind the store reads, so no element of the link view is refused by the reader."""
        kinds = set(LAYER_OF_KIND)
        assert set(get_args(requirement_links.Address.model_fields["kind"].annotation)) == kinds
        address = _validator(resource).schema["$defs"]["address"]
        assert set(address["properties"]["kind"]["enum"]) == kinds
        owned = {kind for kind, layer in LAYER_OF_KIND.items() if layer == "swc" and kind != "swc"}
        assert set(address["allOf"][0]["if"]["properties"]["kind"]["enum"]) == owned


# ---------------------------------------------------------------------------
# The writer
# ---------------------------------------------------------------------------


class TestTheWriter:
    def test_two_writes_of_one_state_give_the_same_bytes(self) -> None:
        approvals = _approvals()
        shuffled = _edited(approvals, lambda d: d["approvals"].reverse())
        first = approvals_bytes(ApprovalsFile.model_validate(approvals))
        assert first == approvals_bytes(ApprovalsFile.model_validate(shuffled))
        assert parse_approvals(first, "f") == ApprovalsFile.model_validate(approvals)
        proposals = ProposalsFile.model_validate(_proposals())
        assert proposals_bytes(proposals) == proposals_bytes(parse_proposals(proposals_bytes(proposals), "f"))
        assert first.endswith(b"\n") and json.loads(first) == json.loads(json.dumps(json.loads(first), sort_keys=True))

    def test_a_requirement_s_entries_follow_the_address_order_no_element_alone_first(self) -> None:
        """The writer orders whatever it is given: an approval of no element without ``instead`` before the links."""
        approvals = _approvals()
        lone = {**approvals["approvals"][3], "requirement": "R-6"}
        approvals["approvals"].append(lone)
        written = json.loads(approvals_bytes(ApprovalsFile.model_validate(approvals)))
        r6 = [entry for entry in written["approvals"] if entry["requirement"] == "R-6"]
        assert [entry.get("instead", entry["target"]) for entry in r6] == [None, PUMP, P_FLOW, CORE]
        proposals = _proposals()
        proposals["proposals"].reverse()
        written = json.loads(proposals_bytes(ProposalsFile.model_validate(proposals)))
        assert [entry["requirement"] for entry in written["proposals"]] == ["R-1", "R-2", "R-3", "R-6", "R-6"]
        assert [entry["group"]["target"] for entry in written["proposals"][3:]] == [PUMP, TASK]

    def test_a_write_creates_the_folder_with_its_gitignore_first(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        data = write_proposals(project, ProposalsFile.model_validate(_proposals()), None)
        store = Path(project.resolved_project_root) / "requirement-links"
        assert sorted(path.name for path in store.iterdir()) == [
            ".gitignore",
            f"{document_stem('Spec')}.proposals.json",
        ]
        assert (store / ".gitignore").read_bytes() == b"*\n"
        stored = read_proposals(project, document_stem("Spec"))
        assert stored is not None
        assert (stored.file, stored.data) == (f"requirement-links/{document_stem('Spec')}.proposals.json", data)

    def test_a_changed_file_refuses_the_write_and_stays_as_it_was(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        read = write_approvals(project, ApprovalsFile.model_validate(_approvals()), None)
        path = requirement_links.store_directory(project) / f"{document_stem('Spec')}.approvals.json"
        outside = _bytes(_edited(_approvals(), _drop("approvals", 3)))
        path.write_bytes(outside)
        with pytest.raises(StoreWriteRefusal) as refused:
            write_approvals(project, ApprovalsFile.model_validate(_edited(_approvals(), _drop("approvals", 0))), read)
        assert refused.value.file == f"requirement-links/{document_stem('Spec')}.approvals.json"
        assert "changed on disk" in refused.value.sentence
        assert path.read_bytes() == outside
        assert sorted(p.name for p in path.parent.iterdir()) == [".gitignore", path.name]

    def test_the_canonical_form_is_sorted_keys_the_unset_slots_absent_and_the_id_order(self) -> None:
        """Each file's bytes are the JSON of exactly its keys, sorted, two-space indented, UTF-8 as written."""
        approvals = _approvals("Spéc")
        approvals["approvals"].insert(1, {**approvals["approvals"][3], "requirement": "R-10", "version": 2**80})
        proposals = _proposals(None)
        for document, parse, render in (
            (approvals, ApprovalsFile.model_validate, approvals_bytes),
            (proposals, ProposalsFile.model_validate, proposals_bytes),
        ):
            shuffled = copy.deepcopy(document)
            entries = "approvals" if "approvals" in shuffled else "proposals"
            shuffled[entries].reverse()
            expected = json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
            assert render(parse(shuffled)) == expected.encode("utf-8")

    def test_a_writer_arriving_inside_another_writers_write_is_refused_and_the_first_lands(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both read the same bytes; the second arrives between the first one's comparison and its rename."""
        project = _project(tmp_path)
        read = write_approvals(project, ApprovalsFile.model_validate(_approvals()), None)
        first, second = (ApprovalsFile.model_validate(_edited(_approvals(), _drop("approvals", i))) for i in (0, 1))
        real_replace = os.replace
        refusals: list[StoreWriteRefusal] = []

        def replace(source: Any, target: Any) -> None:
            if not refusals:
                with pytest.raises(StoreWriteRefusal) as refused:
                    write_approvals(project, second, read)
                refusals.append(refused.value)
            real_replace(source, target)

        monkeypatch.setattr(os, "replace", replace)
        landed = write_approvals(project, first, read)
        assert "another write of this document is under way" in refusals[0].sentence
        stored = read_approvals(project, document_stem("Spec"))
        assert stored is not None and stored.data == landed == approvals_bytes(first)

    def test_a_file_that_appeared_refuses_a_write_expecting_none(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        write_approvals(project, ApprovalsFile.model_validate(_approvals()), None)
        with pytest.raises(StoreWriteRefusal):
            write_approvals(project, ApprovalsFile.model_validate(_approvals()), None)

    def test_a_present_lock_refuses_and_stays(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        store = requirement_links.ensure_store(project)
        lock = store / lock_name(document_stem("Spec"))
        lock.write_bytes(b"")
        with pytest.raises(StoreWriteRefusal) as refused:
            write_approvals(project, ApprovalsFile.model_validate(_approvals()), None)
        assert "another write of this document is under way" in refused.value.sentence
        assert lock.is_file()
        assert not (store / f"{document_stem('Spec')}.approvals.json").exists()

    def test_each_file_has_its_own_lock(self, tmp_path: Path) -> None:
        """A held approvals lock lets the proposals file be written; its own lock refuses it."""
        project = _project(tmp_path)
        store = requirement_links.ensure_store(project)
        stem = document_stem("Spec")
        approvals_lock = store / lock_name(stem)
        approvals_lock.write_bytes(b"")
        data = write_proposals(project, ProposalsFile.model_validate(_proposals()), None)
        proposals_lock = store / lock_name(stem, requirement_links.PROPOSALS_SUFFIX)
        proposals_lock.write_bytes(b"")
        with pytest.raises(StoreWriteRefusal) as refused:
            write_proposals(project, ProposalsFile.model_validate(_proposals()), data)
        assert f"{proposals_lock.name} exists" in refused.value.sentence
        assert approvals_lock.is_file() and proposals_lock.is_file()

    def test_a_failing_rename_leaves_the_file_the_lock_and_no_sibling(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        read = write_approvals(project, ApprovalsFile.model_validate(_approvals()), None)

        def replace(source: Any, target: Any) -> None:
            raise OSError("injected rename failure")

        monkeypatch.setattr(os, "replace", replace)
        with pytest.raises(OSError, match="injected"):
            write_approvals(project, ApprovalsFile.model_validate(_edited(_approvals(), _drop("approvals", 0))), read)
        store = requirement_links.store_directory(project)
        assert files_of(store) == {".gitignore": b"*\n", f"{document_stem('Spec')}.approvals.json": read}

    def test_two_writers_holding_the_same_read_bytes_land_exactly_one_write(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        read = write_approvals(project, ApprovalsFile.model_validate(_approvals()), None)
        expected = tmp_path / "read.json"
        expected.write_bytes(read)
        states = [_edited(_approvals(), _drop("approvals", index)) for index in (0, 1)]
        probe = (
            "import json, sys\n"
            "from pathlib import Path\n"
            "from swcraft_tools.project import require_project\n"
            "from swcraft_tools import requirement_links as links\n"
            "project = require_project(sys.argv[1])\n"
            "state = links.ApprovalsFile.model_validate(json.loads(sys.argv[3]))\n"
            "data, stem = links.approvals_bytes(state), links.document_stem(state.document)\n"
            "expected = Path(sys.argv[2]).read_bytes()\n"
            "def change(current):\n"
            "    if current != expected:\n"
            "        raise links.StoreWriteRefusal(stem, 'changed on disk since it was read')\n"
            "    return data, None\n"
            "try:\n"
            "    links.update_store_file(project, stem, links.APPROVALS_SUFFIX, change)\n"
            "    print('WROTE')\n"
            "except links.StoreWriteRefusal:\n"
            "    print('REFUSED')\n"
        )
        manifest = str(Path(project.resolved_project_root) / "swcraft.yaml")
        writers = [
            subprocess.Popen(
                [sys.executable, "-c", probe, manifest, str(expected), json.dumps(state)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
            for state in states
        ]
        answers = [writer.communicate(timeout=120) for writer in writers]
        outcomes = [out.strip() for out, _ in answers]
        assert sorted(outcomes) == ["REFUSED", "WROTE"], answers
        landed = states[outcomes.index("WROTE")]
        stored = read_approvals(project, document_stem("Spec"))
        assert stored is not None
        assert stored.data == approvals_bytes(ApprovalsFile.model_validate(landed))
        assert sorted(path.name for path in requirement_links.store_directory(project).iterdir()) == [
            ".gitignore",
            f"{document_stem('Spec')}.approvals.json",
        ]


# ---------------------------------------------------------------------------
# The lock's takeover
# ---------------------------------------------------------------------------

SPEC_FILE = f"requirement-links/{document_stem('Spec')}.approvals.json"

_TAKER = (
    "import sys\n"
    "from pathlib import Path\n"
    "from swcraft_tools.requirement_links import StoreWriteRefusal, held_locks\n"
    "try:\n"
    "    with held_locks(Path(sys.argv[1]), [(sys.argv[2], 'f')]):\n"
    "        print('WON', flush=True)\n"
    "        sys.stdin.read()\n"
    "except StoreWriteRefusal:\n"
    "    print('REFUSED', flush=True)\n"
)


def _aged(path: Path, seconds: float, content: bytes = b"") -> Path:
    """Write *path* with *content*, modified *seconds* ago."""
    path.write_bytes(content)
    moment = time.time() - seconds
    os.utime(path, (moment, moment))
    return path


def _spec_lock(project: SwcraftProject, seconds: float) -> Path:
    """The lock of the document ``Spec``, modified *seconds* ago."""
    return _aged(requirement_links.ensure_store(project) / lock_name(document_stem("Spec")), seconds)


def _write_spec(project: SwcraftProject) -> bytes:
    return write_approvals(project, ApprovalsFile.model_validate(_approvals()), None)


DEAD = DEAD_LOCK_SECONDS + 5
YOUNG = DEAD_LOCK_SECONDS - 30


class TestTheLockTakeover:
    def test_a_dead_lock_is_taken_over_and_the_write_lands(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        _spec_lock(project, DEAD)
        data = _write_spec(project)
        assert files_of(requirement_links.store_directory(project)) == {
            ".gitignore": b"*\n",
            f"{document_stem('Spec')}.approvals.json": data,
        }

    def test_a_young_lock_refuses_and_is_left_byte_for_byte(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        lock = _aged(requirement_links.ensure_store(project) / lock_name(document_stem("Spec")), YOUNG, b"held")
        before = lock.stat().st_mtime_ns
        with pytest.raises(StoreWriteRefusal) as refused:
            _write_spec(project)
        assert (refused.value.file, "under way" in refused.value.sentence) == (SPEC_FILE, True)
        assert (lock.read_bytes(), lock.stat().st_mtime_ns) == (b"held", before)
        assert sorted(files_of(lock.parent)) == [".gitignore", lock.name]

    def test_a_dead_lock_under_a_young_takeover_refuses_and_both_stay(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        lock = _spec_lock(project, DEAD)
        marker = _aged(lock.with_name(lock.name + TAKEOVER_SUFFIX), YOUNG)
        with pytest.raises(StoreWriteRefusal):
            _write_spec(project)
        assert sorted(files_of(lock.parent)) == [".gitignore", lock.name, marker.name]

    def test_a_dead_takeover_left_by_a_killed_taker_is_taken_over_too(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        lock = _spec_lock(project, DEAD)
        _aged(lock.with_name(lock.name + TAKEOVER_SUFFIX), DEAD)
        _write_spec(project)
        assert sorted(files_of(lock.parent)) == [".gitignore", f"{document_stem('Spec')}.approvals.json"]

    def test_a_lock_taken_over_since_the_first_look_is_not_removed_by_the_late_taker(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The late taker saw the dead lock; the winner then took it over and holds its fresh lock."""
        project = _project(tmp_path)
        lock = _spec_lock(project, DEAD)
        look = requirement_links._age
        winner = contextlib.ExitStack()
        held: list[os.stat_result] = []

        def age(path: Path) -> float | None:
            seen = look(path)
            if not held:
                held.append(lock.lstat())  # a placeholder, so the winner's own looks pass through
                winner.enter_context(requirement_links.held_locks(lock.parent, [(document_stem("Spec"), SPEC_FILE)]))
                held[0] = lock.lstat()
            return seen

        monkeypatch.setattr(requirement_links, "_age", age)
        with winner:
            with pytest.raises(StoreWriteRefusal):
                _write_spec(project)
            assert os.path.samestat(lock.lstat(), held[0])
            assert sorted(files_of(lock.parent)) == [".gitignore", lock.name]
        assert sorted(files_of(lock.parent)) == [".gitignore"]

    def test_a_taker_arriving_during_a_takeover_refuses_and_the_first_wins(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        lock = _spec_lock(project, DEAD)
        look = requirement_links._age
        looks: list[Path] = []

        def age(path: Path) -> float | None:
            looks.append(path)
            if len(looks) == 2:  # the first taker holds the takeover marker and looks again
                assert lock.with_name(lock.name + TAKEOVER_SUFFIX).is_file()
                with pytest.raises(StoreWriteRefusal):
                    _write_spec(project)
            return look(path)

        monkeypatch.setattr(requirement_links, "_age", age)
        data = _write_spec(project)
        assert files_of(lock.parent) == {".gitignore": b"*\n", f"{document_stem('Spec')}.approvals.json": data}

    def test_a_dead_lock_gone_before_the_second_look_is_created_under_the_marker(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        lock = _spec_lock(project, DEAD)
        look = requirement_links._age
        looks: list[Path] = []

        def age(path: Path) -> float | None:
            looks.append(path)
            if len(looks) == 2:  # under the marker: the dead lock went in the meantime
                lock.unlink()
            return look(path)

        monkeypatch.setattr(requirement_links, "_age", age)
        data = _write_spec(project)
        assert looks == [lock, lock]
        assert files_of(lock.parent) == {".gitignore": b"*\n", f"{document_stem('Spec')}.approvals.json": data}

    def test_a_lock_created_after_the_dead_one_was_removed_refuses_and_stays(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        lock = _spec_lock(project, DEAD)
        create = requirement_links._create_lock
        created: list[Path] = []

        def create_lock(path: Path) -> str | None:
            created.append(path)
            if len(created) == 3:  # the lock, the marker, then the lock again: another writer was first
                path.write_bytes(b"another writer")
            return create(path)

        monkeypatch.setattr(requirement_links, "_create_lock", create_lock)
        with pytest.raises(StoreWriteRefusal):
            _write_spec(project)
        assert created == [lock, lock.with_name(lock.name + TAKEOVER_SUFFIX), lock]
        assert files_of(lock.parent) == {".gitignore": b"*\n", lock.name: b"another writer"}

    @pytest.mark.parametrize(("seconds", "taken"), [(DEAD_LOCK_SECONDS, False), (DEAD_LOCK_SECONDS + 0.001, True)])
    def test_a_lock_is_dead_only_past_ten_minutes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seconds: float, taken: bool
    ) -> None:
        project = _project(tmp_path)
        lock = requirement_links.ensure_store(project) / lock_name(document_stem("Spec"))
        lock.write_bytes(b"")
        moment = 1_000_000_000.0
        os.utime(lock, (moment, moment))
        monkeypatch.setattr(requirement_links.time, "time", lambda: moment + seconds)
        if taken:
            _write_spec(project)
            assert not lock.exists()
        else:
            with pytest.raises(StoreWriteRefusal):
                _write_spec(project)
            assert lock.stat().st_mtime == moment

    def test_takers_in_four_processes_on_one_dead_lock_give_one_winner(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        lock = _spec_lock(project, DEAD)
        log = (tmp_path / "takers.log").open("w", encoding="utf-8", newline="\n")
        with log:
            takers = [
                subprocess.Popen(
                    [sys.executable, "-c", _TAKER, str(lock.parent), document_stem("Spec")],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=log,
                    text=True,
                    encoding="utf-8",
                )
                for _ in range(4)
            ]
            # A winner holds its lock until every taker has answered, so each one tried while it was held.
            outcomes = [taker.stdout.readline().strip() for taker in takers if taker.stdout is not None]
            for taker in takers:
                if taker.stdin is not None:
                    taker.stdin.close()
                taker.wait(timeout=120)
        assert sorted(outcomes) == ["REFUSED", "REFUSED", "REFUSED", "WON"], (tmp_path / "takers.log").read_text(
            encoding="utf-8"
        )
        assert sorted(files_of(lock.parent)) == [".gitignore"]

    def test_a_holder_frees_only_its_own_lock(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        directory = requirement_links.ensure_store(project)
        lock = directory / lock_name(document_stem("Spec"))
        with requirement_links.held_locks(directory, [(document_stem("Spec"), SPEC_FILE)]):
            lock.unlink()
            lock.write_bytes(b"another holder")
        assert lock.read_bytes() == b"another holder"

    def test_a_held_lock_holds_a_random_token_of_its_own(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        directory = requirement_links.ensure_store(project)
        lock = directory / lock_name(document_stem("Spec"))
        tokens = []
        for _ in range(2):
            with requirement_links.held_locks(directory, [(document_stem("Spec"), SPEC_FILE)]):
                tokens.append(lock.read_bytes())
        assert [re.fullmatch(rb"[0-9a-f]{32}", token) is not None for token in tokens] == [True, True]
        assert tokens[0] != tokens[1]
        assert not lock.exists()

    @pytest.mark.parametrize("content", [b"another holder", b"", None], ids=["foreign", "empty", "a-directory"])
    def test_a_lock_rewritten_in_place_is_not_freed_by_its_first_holder(
        self, tmp_path: Path, content: bytes | None
    ) -> None:
        """The same file, now another holder's: what an inode a system hands on again looks like to the first."""
        project = _project(tmp_path)
        directory = requirement_links.ensure_store(project)
        lock = directory / lock_name(document_stem("Spec"))
        with requirement_links.held_locks(directory, [(document_stem("Spec"), SPEC_FILE)]):
            if content is None:
                lock.unlink()
                lock.mkdir()
            else:
                identity = lock.lstat()
                lock.write_bytes(content)
                assert os.path.samestat(lock.lstat(), identity)
        if content is None:
            assert lock.is_dir()
        else:
            assert lock.read_bytes() == content

    def test_a_takeover_marker_rewritten_in_place_is_not_freed_by_its_taker(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        lock = _spec_lock(project, DEAD)
        marker = lock.with_name(lock.name + TAKEOVER_SUFFIX)
        look = requirement_links._age
        looks: list[Path] = []

        def age(path: Path) -> float | None:
            looks.append(path)
            if len(looks) == 2:  # the taker holds the marker; another taker's content lands in the same file
                identity = marker.lstat()
                marker.write_bytes(b"another taker")
                assert os.path.samestat(marker.lstat(), identity)
            return look(path)

        monkeypatch.setattr(requirement_links, "_age", age)
        data = _write_spec(project)
        assert looks == [lock, lock]
        assert files_of(lock.parent) == {
            ".gitignore": b"*\n",
            marker.name: b"another taker",
            f"{document_stem('Spec')}.approvals.json": data,
        }

    @pytest.mark.parametrize("listed", [True, False])
    def test_a_lock_the_system_refuses_to_create_is_held_only_while_its_name_is_listed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, listed: bool
    ) -> None:
        """A delete-pending lock (Windows) refuses with the held sentence; a refusal with no entry stays raw."""
        project = _project(tmp_path)
        lock = requirement_links.ensure_store(project) / lock_name(document_stem("Spec"))
        if listed:
            lock.write_bytes(b"")
        create = exclusive_create.create_new
        refused: list[Path] = []

        def create_new(path: Any, mode: int = 0o666) -> int:
            if Path(path) == lock:
                refused.append(lock)
                raise PermissionError("injected: delete pending")
            return create(path, mode)

        monkeypatch.setattr(exclusive_create, "create_new", create_new)
        if listed:
            with pytest.raises(StoreWriteRefusal) as refusal:
                _write_spec(project)
            assert (refusal.value.file, "under way" in refusal.value.sentence) == (SPEC_FILE, True)
        else:
            with pytest.raises(PermissionError, match="injected"):
                _write_spec(project)
        assert refused == [lock]
        assert sorted(files_of(lock.parent)) == [".gitignore", *([lock.name] if listed else [])]


# ---------------------------------------------------------------------------
# Git, and the clean
# ---------------------------------------------------------------------------


def _write_both(project: SwcraftProject) -> list[str]:
    write_proposals(project, ProposalsFile.model_validate(_proposals()), None)
    write_approvals(project, ApprovalsFile.model_validate(_approvals(None)), None)
    return sorted(f"requirement-links/{path.name}" for path in requirement_links.store_directory(project).iterdir())


def _assert_ignored(repository: Path, names: list[str]) -> None:
    status = git("status", "--porcelain", "--untracked-files=all", cwd=repository).stdout.splitlines()
    assert [line for line in status if "requirement-links" in line] == []
    ignored = git("check-ignore", *names, cwd=repository).stdout.splitlines()
    assert sorted(ignored) == names


class TestGit:
    def test_a_project_from_the_template_shows_nothing_of_the_store(self, tmp_path: Path) -> None:
        directory = init_project(tmp_path / "project")
        git("init", cwd=directory)
        names = _write_both(require_project(str(directory / "swcraft.yaml")))
        assert len(names) == 3
        _assert_ignored(directory, names)

    def test_a_repository_with_an_empty_root_gitignore_shows_nothing_either(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        directory = Path(project.resolved_project_root)
        (directory / ".gitignore").write_bytes(b"")
        git("init", cwd=directory)
        _assert_ignored(directory, _write_both(project))

    def test_a_deleted_gitignore_is_restored_by_the_next_write(self, tmp_path: Path) -> None:
        project = _project(tmp_path)
        directory = Path(project.resolved_project_root)
        git("init", cwd=directory)
        names = _write_both(project)
        ignore = requirement_links.store_directory(project) / ".gitignore"
        ignore.unlink()
        stored = read_proposals(project, document_stem("Spec"))
        assert stored is not None
        write_proposals(
            project, ProposalsFile.model_validate(_edited(_proposals(), _drop("proposals", 1))), stored.data
        )
        assert ignore.read_bytes() == b"*\n"
        _assert_ignored(directory, names)


def test_clean_outputs_leaves_the_store_byte_for_byte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp_path)
    directory = Path(project.resolved_project_root)
    _write_both(project)
    (directory / "dist").mkdir()
    (directory / "dist" / "needs.json").write_bytes(b"{}")
    store = requirement_links.store_directory(project)
    before = files_of(store)
    code, _, _ = run_swcraft(["clean-outputs", "--project", str(directory / "swcraft.yaml")], monkeypatch, capsys)
    assert code == 0
    assert not (directory / "dist" / "needs.json").exists()
    assert files_of(store) == before
