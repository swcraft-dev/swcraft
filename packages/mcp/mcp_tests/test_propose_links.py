"""The ``propose_links`` MCP tool, driven through ``tools/call``: the part, the hand-in, the refusal and the bound.

The tool is a thin call of ``requirement_link_parts.propose_links``, whose queue, hand-in checks and save are
held by ``packages/tools/tests/test_requirement_link_parts.py``; this module holds what the server adds: the client's
name from the handshake, one model read per call, the response budget, a refusal as a tool error naming every fault,
and no storage path in any reply.

**What this module does not reach.** A refusal of the model's identities (an ambiguous identity, two elements of one
label, two documents of one stem) is not driven here: it is the module's sentence, held by its own tests, and the
server passes it on as it passes on the hand-in's faults. The large model is ``scale_model``'s, whose texts are
short; the long case gives each requirement one kept field of :data:`LONG_FIELD` characters, so the bound is shown at
those two sizes, not at the longest texts a document may hold.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest
import swcraft_mcp.server as server
from cli_runner import run_swcraft
from fastmcp import Client
from fastmcp.exceptions import ToolError
from link_store_support import PLANT, imported_project, write_store
from mcp.types import Implementation
from model_builders import answer_own_names
from protocol_client import ToolCallResult, body_of, call, list_tools, tool_names
from single_read_support import read_twice
from swcraft_tools.editing import read as read_mod
from swcraft_tools.link_identity import requirement_link_sites
from swcraft_tools.model_state import load_model_state
from swcraft_tools.project import SwcraftProject, require_project
from swcraft_tools.requirement_link_parts import (
    PART_SIZE,
    REASON_LENGTH,
    LinkAsk,
    PartBound,
    ProposeLinksRefusal,
    propose_links,
)
from swcraft_tools.requirement_links import (
    TOPIC_LENGTH,
    context_fingerprint,
    document_stem,
    link_fingerprint,
    read_proposals,
    store_directory,
)
from swcraft_tools.wire_unit import escaped_bytes
from trace_models import LARGE_DOCUMENT, scale_model, write_project
from tracked_files_support import listed_files

IDS = [f"PL-{number}" for number in range(1, 15)]
CLIENT = "probe-client"
REPO_ROOT = Path(__file__).resolve().parents[3]

#: The withdrawn rule, an element named only for a part it does itself and never for one it is involved in, which
#: read a composition as merely involved in what its components do: held as a ban on its two wordings, *because it
#: is involved* and *fulfils ... itself* within one clause. Not reached: another wording of the same rule.
WITHDRAWN = re.compile(r"because it is involved|fulfils\b[^.;:]{0,40}?\bitself", re.IGNORECASE)
#: The open texts the withdrawn rule may not stand in, as git lists them (tracked, or untracked and not ignored, so
#: no build output): the root's documents, the guide, the notes, the examples, the scripts, the extension and each
#: package's sources and documents. Not reached: the test trees, which hold the ban's own pattern; the closed records
#: have a half of their own.
WITHDRAWN_ROOTS = (
    "CONTRIBUTING.md",
    "README.md",
    "docs/guide",
    "docs/release-notes",
    "examples",
    "packages/agent/README.md",
    "packages/agent/src",
    "packages/mcp/README.md",
    "packages/mcp/src",
    "packages/specimens/README.md",
    "packages/specimens/src",
    "packages/tools/README.md",
    "packages/tools/src",
    "scripts",
    "vscode_extension",
)
#: Text suffixes only, read as strict UTF-8: a binary file is never read, and a file that does not decode fails the
#: ban instead of passing it on replacement characters.
WITHDRAWN_SUFFIXES = (".json", ".md", ".py", ".ts", ".toml", ".yaml")

#: The large case: thirteen thousand requirements, four thousand in one document, 150 components of ten ports and
#: three runnables, 2 100 elements a hand-in may name, beside the interface of each component's ports, which it may not.
REQUIREMENTS = 13_000
LARGE = 4_000
COMPONENTS = 150
TARGETS = COMPONENTS * (1 + 10 + 3)
#: The large document's requirements not linked in the model and already proposed, one component after another, so
#: the part carries a full list of groups so far and more beside it.
PROPOSED = 1_500


def _need(identifier: str) -> dict[str, Any]:
    number = identifier.split("-")[1]
    text = f"The coolant unit {number} shall keep its flow within the limit {number}."
    return {"id": identifier, "title": f"Unit {number}", "content": text, "type": "req", "document": PLANT}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> SwcraftProject:
    """Fourteen requirements of one document, served."""
    served = imported_project(tmp_path / "served", monkeypatch, capsys, needs=[_need(i) for i in IDS])
    monkeypatch.setenv("SWCRAFT_MANIFEST", str(Path(served.resolved_project_root) / "swcraft.yaml"))
    server._PROJECT = None
    return served


async def _acall(arguments: dict[str, Any]) -> ToolCallResult:
    """One ``propose_links`` call from a client whose handshake names it :data:`CLIENT`."""
    async with Client(server.mcp, client_info=Implementation(name=CLIENT, version="1.0")) as client:
        result = await client.call_tool("propose_links", arguments)
    texts = tuple(block.text for block in result.content if getattr(block, "type", None) == "text")
    return ToolCallResult(structured=body_of(result), texts=texts)


def _call(**arguments: Any) -> ToolCallResult:
    return asyncio.run(_acall(arguments))


def _hand_in(answer: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """A hand-in answering every requirement of *answer*'s part in one group of ``Pump``."""
    identifiers = [entry["id"] for entry in answer["part"]["requirements"]]
    group = {"element": "swc:Pump", "requirements": identifiers, "reason": "it delivers the flow"}
    return {"token": answer["part"]["token"], "model": "unknown", "groups": [group], "unclear": [], **changes}


def _proposals_bytes(project: SwcraftProject) -> bytes:
    return (store_directory(project) / f"{document_stem(PLANT)}.proposals.json").read_bytes()


def _flat(text: str) -> str:
    return " ".join(text.split())


def withdrawn_texts() -> list[Path]:
    """Every open text of :data:`WITHDRAWN_ROOTS` git lists, less the tests and the guide's copy of the notes."""
    names = listed_files(*WITHDRAWN_ROOTS, suffixes=WITHDRAWN_SUFFIXES)
    left_out = ("docs/guide/release-notes/", "scripts/tests/")
    return [
        REPO_ROOT / name
        for name in names
        if not name.startswith(left_out) and not name.endswith(".test.ts") and (REPO_ROOT / name).is_file()
    ]


def withdrawn_hits(paths: list[Path], root: Path) -> list[str]:
    """Each of *paths*, relative to *root*, whose text holds the withdrawn rule, line breaks read as spaces."""
    return [
        path.relative_to(root).as_posix() for path in paths if WITHDRAWN.search(_flat(path.read_text(encoding="utf-8")))
    ]


class TestTheRules:
    def test_no_answer_and_no_open_text_holds_the_withdrawn_rule(self, project: SwcraftProject) -> None:
        (tool,) = [tool for tool in list_tools() if tool.name == "propose_links"]
        assert WITHDRAWN.search(_flat(tool.description or "")) is None
        assert WITHDRAWN.search(_call(document=PLANT).structured["next"]) is None
        texts = withdrawn_texts()
        assert len(texts) > 100, "the premise: the walk reaches the open texts"
        assert withdrawn_hits(texts, REPO_ROOT) == []

    def test_the_ban_finds_the_withdrawn_rule_across_a_line_break(self, tmp_path: Path) -> None:
        page = tmp_path / "docs" / "guide" / "page.md"
        page.parent.mkdir(parents=True)
        page.write_text("Name an element only for a part it fulfils\nitself.\n", encoding="utf-8", newline="\n")
        assert withdrawn_hits([page], tmp_path) == ["docs/guide/page.md"]


class TestTheTool:
    def test_it_is_on_the_surface(self) -> None:
        assert "propose_links" in tool_names()

    def test_the_figures_of_its_description_are_the_modules_limits(self) -> None:
        """A reason of 1 to :data:`REASON_LENGTH` characters, a topic of up to :data:`TOPIC_LENGTH`, and no other."""
        (tool,) = [tool for tool in list_tools() if tool.name == "propose_links"]
        figures = {int(figure) for figure in re.findall(r"\d+", tool.description or "")}
        assert figures == {1, REASON_LENGTH, TOPIC_LENGTH}

    def test_a_part_then_a_hand_in_saved_with_the_client_from_the_handshake(self, project: SwcraftProject) -> None:
        first = _call(document=PLANT).structured
        assert first["document"] == PLANT
        assert {entry["id"] for entry in first["part"]["requirements"]} <= set(IDS)

        answer = _call(document=PLANT, hand_in=_hand_in(first, model="a model of its own")).structured

        assert answer["handed_in"]["token"] == first["part"]["token"]
        stored = read_proposals(project, document_stem(PLANT))
        assert stored is not None
        (handed,) = stored.content.parts
        assert (handed.token, handed.client, handed.model) == (first["part"]["token"], CLIENT, "a model of its own")
        assert {entry.requirement for entry in stored.content.proposals} == {
            entry["id"] for entry in first["part"]["requirements"]
        }

    def test_a_requirement_in_two_groups_reaches_the_store_as_one_entry_per_element(
        self, project: SwcraftProject
    ) -> None:
        first = _call(document=PLANT).structured
        (group,) = _hand_in(first)["groups"]
        both = group["requirements"][0]
        second = {"element": "swc:Valve", "requirements": [both], "reason": "it limits the flow"}
        answer = _call(document=PLANT, hand_in=_hand_in(first, groups=[group, second])).structured

        assert answer["handed_in"]["requirements"] == len(group["requirements"])
        stored = read_proposals(project, document_stem(PLANT))
        assert stored is not None
        named = sorted(entry.group.target.name for entry in stored.content.proposals if entry.requirement == both)
        assert named == ["Pump", "Valve"]

    def test_the_open_part_is_answered_again_until_it_is_handed_in(self, project: SwcraftProject) -> None:
        first = _call(document=PLANT).structured
        assert _call(document=PLANT).structured["part"] == first["part"]

    def test_a_topic_reaches_the_store_with_its_white_space_folded(self, project: SwcraftProject) -> None:
        first = _call(document=PLANT).structured
        (group,) = _hand_in(first)["groups"]
        _call(document=PLANT, hand_in=_hand_in(first, groups=[{**group, "topic": "  Flow   limits "}]))

        stored = read_proposals(project, document_stem(PLANT))
        assert stored is not None and stored.content.proposals
        assert {entry.group.topic for entry in stored.content.proposals} == {"Flow limits"}

    def test_a_call_reads_each_model_file_once_and_only_in_its_block(
        self, project: SwcraftProject, reads: list[tuple[Path, bool]]
    ) -> None:
        first = _call(document=PLANT).structured
        reads.clear()
        _call(document=PLANT, hand_in=_hand_in(first))
        assert reads, "the call read nothing, so the count says nothing"
        assert read_twice(reads) == {}
        assert all(in_block for _, in_block in reads), [file for file, in_block in reads if not in_block]


class TestARefusal:
    def test_a_faulty_hand_in_is_a_tool_error_naming_every_fault_and_saving_nothing(
        self, project: SwcraftProject
    ) -> None:
        first = _call(document=PLANT).structured
        before = _proposals_bytes(project)
        identifiers = [entry["id"] for entry in first["part"]["requirements"]]
        faulty = _hand_in(
            first,
            groups=[{"element": "swc:Pmp", "requirements": identifiers[1:], "reason": ""}],
        )

        with pytest.raises(ToolError) as refused:
            _call(document=PLANT, hand_in=faulty)

        with pytest.raises(ProposeLinksRefusal) as direct:
            propose_links(project, LinkAsk(document=PLANT, hand_in=faulty), PartBound(budget=10**9))
        assert len(direct.value.faults) >= 3, "the premise: an unknown element, a missing id and an empty reason"
        assert all(fault in str(refused.value) for fault in direct.value.faults)
        assert _proposals_bytes(project) == before
        assert _call(document=PLANT).structured["part"]["token"] == first["part"]["token"]

    def test_a_topic_too_long_is_a_tool_error_naming_its_requirement(self, project: SwcraftProject) -> None:
        first = _call(document=PLANT).structured
        before = _proposals_bytes(project)
        (group,) = _hand_in(first)["groups"]
        with pytest.raises(ToolError) as refused:
            _call(document=PLANT, hand_in=_hand_in(first, groups=[{**group, "topic": "t" * 61}]))
        assert "groups/0/topic" in str(refused.value) and f"'{group['requirements'][0]}'" in str(refused.value)
        assert _proposals_bytes(project) == before

    def test_a_document_the_model_does_not_hold_is_a_tool_error(self, project: SwcraftProject) -> None:
        with pytest.raises(ToolError) as refused:
            call("propose_links", document="Plant Specs")
        assert "Plant Spec" in str(refused.value)

    def test_elements_beside_a_hand_in_is_a_tool_error(self, project: SwcraftProject) -> None:
        first = _call(document=PLANT).structured
        with pytest.raises(ToolError) as refused:
            call("propose_links", document=PLANT, hand_in=_hand_in(first), elements_after="")
        assert "one at a time" in str(refused.value)


class TestTheAnswersAreReadAtEachCall:
    """A running server reads the import's answers at each call, as it reads the model: they decide the team fields."""

    @pytest.fixture
    def team(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> SwcraftProject:
        """The fourteen requirements with a safety class and a note, the answers keeping the safety class, served."""
        needs = [{**_need(i), "safety_class": "QM", "notes": f"n {i}"} for i in IDS]
        served = imported_project(tmp_path / "team", monkeypatch, capsys, needs=needs, context=("safety_class",))
        monkeypatch.setenv("SWCRAFT_MANIFEST", str(Path(served.resolved_project_root) / "swcraft.yaml"))
        server._PROJECT = None
        return served

    def test_a_field_kept_by_a_re_import_reaches_the_running_server(
        self, team: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        answer = _call(document=PLANT).structured
        held = server._PROJECT
        proposed: list[str] = []
        while not answer.get("done"):
            assert all("notes" not in entry["team_fields"] for entry in answer["part"]["requirements"])
            proposed += [entry["id"] for entry in answer["part"]["requirements"]]
            answer = _call(document=PLANT, hand_in=_hand_in(answer)).structured
        manifest = Path(team.resolved_project_root) / "swcraft.yaml"
        source = Path(team.resolved_project_root).parent / "team-needs" / "needs.json"
        answer_own_names(manifest, source, context=("safety_class", "notes"))
        argv = ["import", "requirements", "--source", str(source), "--project", str(manifest)]
        code, out, err = run_swcraft(argv, monkeypatch, capsys)
        assert code == 0, out + err

        again = _call(document=PLANT).structured

        assert server._PROJECT is held, "the premise: one running server, its project loaded once"
        assert again["progress"] == {"proposed": 0, "total": len(proposed)}
        shown = {entry["id"]: entry["team_fields"] for entry in again["part"]["requirements"]}
        assert shown and set(shown) <= set(proposed)
        assert all(fields["notes"] == f"n {identifier}" for identifier, fields in shown.items())

    def test_a_manifest_unreadable_at_the_call_refuses_it_and_saves_nothing(self, project: SwcraftProject) -> None:
        first = _call(document=PLANT).structured
        before = _proposals_bytes(project)
        manifest = Path(project.resolved_project_root) / "swcraft.yaml"
        aside = manifest.rename(manifest.with_name("aside.yaml"))

        with pytest.raises(ToolError) as refused:
            _call(document=PLANT, hand_in=_hand_in(first))

        assert str(refused.value) == (
            "propose_links refused this call; nothing was saved:\n- the import's answers cannot be read from the "
            "project's manifest (FileNotFoundError); make it readable and valid, then call the tool again"
        )
        assert _proposals_bytes(project) == before
        aside.rename(manifest)
        assert _call(document=PLANT, hand_in=_hand_in(first)).structured["handed_in"]["token"] == first["part"]["token"]


class TestNoReplyNamesWhereTheProjectIsStored:
    def test_neither_a_part_a_hand_in_an_element_page_nor_a_refusal(self, project: SwcraftProject) -> None:
        root = Path(project.resolved_project_root)
        spellings = {str(root), root.as_posix(), str(root.resolve()), root.resolve().as_posix()}
        first = _call(document=PLANT)
        texts = [*first.texts, *_call(document=PLANT, elements_after="").texts]
        with pytest.raises(ToolError) as refused:
            _call(document=PLANT, hand_in={**_hand_in(first.structured), "token": "0" * 32})
        texts.append(str(refused.value))
        texts.extend(_call(document=PLANT, hand_in=_hand_in(first.structured)).texts)
        assert [text for text in texts if any(spelling in text for spelling in spellings)] == []


@pytest.fixture
def large(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SwcraftProject:
    """The large model served, :data:`PROPOSED` of its large document's unlinked requirements proposed."""
    manifest = write_project(
        scale_model(requirements=REQUIREMENTS, components=COMPONENTS, large_document=LARGE), tmp_path / "large"
    )
    served = require_project(str(manifest))
    state = load_model_state(served.resolved_model_root)
    linked = requirement_link_sites(state.layers)
    in_document = [requirement for requirement in state["requirements"] if requirement.document == LARGE_DOCUMENT]
    assert len(in_document) == LARGE
    requirements = [requirement for requirement in in_document if requirement.id not in linked]
    proposals = [
        {
            "requirement": requirement.id,
            "version": requirement.version,
            "fingerprint": link_fingerprint(requirement),
            "context": context_fingerprint(requirement, served.requirements_import),
            "by": "ai",
            "group": {"target": {"kind": "swc", "owner": None, "name": f"Unit{index % COMPONENTS}"}, "reason": "r"},
        }
        for index, requirement in enumerate(requirements[:PROPOSED])
    ]
    write_store(served, LARGE_DOCUMENT, [], proposals)
    monkeypatch.setenv("SWCRAFT_MANIFEST", str(manifest))
    server._PROJECT = None
    return served


class TestTheBudgetAtScale:
    def test_a_whole_part_with_its_groups_so_far_fits_the_budget(self, large: SwcraftProject) -> None:
        answer = call("propose_links", document=LARGE_DOCUMENT)
        (text,) = answer.texts
        body = answer.structured

        assert escaped_bytes(text) <= read_mod.RESPONSE_BUDGET_WIRE_BYTES
        assert len(body["part"]["requirements"]) >= PART_SIZE, "a part of the chosen size, never made smaller"
        assert len(body["groups_so_far"]) == 60 and body["groups_more"] == COMPONENTS - 60

    def test_the_elements_page_under_the_budget_and_name_each_element_once(self, large: SwcraftProject) -> None:
        labels: list[str] = []
        after: str | None = ""
        pages = 0
        while after is not None:
            page = call("propose_links", document=LARGE_DOCUMENT, elements_after=after)
            (text,) = page.texts
            assert escaped_bytes(text) <= read_mod.RESPONSE_BUDGET_WIRE_BYTES
            labels.extend(element["label"] for element in page.structured["elements"])
            after = page.structured["elements_next"]
            pages += 1
        assert pages > 1, "the premise: the list does not fit one answer"
        assert len(labels) == len(set(labels)) == TARGETS


#: The long case: one document of :data:`REQUIREMENTS` imported requirements, each with a ticked field this long.
LONG_FIELD = 2_000


@pytest.fixture
def long_fields(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> SwcraftProject:
    """One document of thirteen thousand imported requirements, each keeping a long ``notes`` field, served."""
    needs = [
        {**_need(f"PL-{number}"), "notes": f"note {number} " + "n" * LONG_FIELD, "reviewer": "R. Doe"}
        for number in range(1, REQUIREMENTS + 1)
    ]
    model = scale_model(requirements=0, components=COMPONENTS)
    served = imported_project(tmp_path / "long", monkeypatch, capsys, needs=needs, model=model, context=("notes",))
    monkeypatch.setenv("SWCRAFT_MANIFEST", str(Path(served.resolved_project_root) / "swcraft.yaml"))
    server._PROJECT = None
    return served


def test_long_team_fields_make_the_part_smaller_inside_the_budget_and_whole(long_fields: SwcraftProject) -> None:
    answer = call("propose_links", document=PLANT)
    (text,) = answer.texts
    entries = answer.structured["part"]["requirements"]

    assert escaped_bytes(text) <= read_mod.RESPONSE_BUDGET_WIRE_BYTES
    assert 1 < len(entries) < PART_SIZE
    assert answer.structured["progress"]["total"] == REQUIREMENTS
    for entry in entries:
        number = entry["id"].split("-")[1]
        assert entry["team_fields"] == {"type": "req", "notes": f"note {number} " + "n" * LONG_FIELD}
    assert "R. Doe" not in text


def test_the_reply_is_the_modules_answer_as_one_json_text(project: SwcraftProject) -> None:
    answer = _call(document=PLANT)
    (text,) = answer.texts
    assert json.loads(text) == answer.structured
