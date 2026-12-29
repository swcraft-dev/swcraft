"""The AI's proposals part by part: the spread, the hand-in's checks, the save and the queue.

The model is the links store's (:func:`link_store_support.store_model`) with fourteen requirements in one document,
written by the product's import; the store is written by its own writer and by :func:`propose_links`, the MCP tool's
one call.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from cli_runner import run_swcraft
from link_store_support import (
    GONE,
    OUTSIDE,
    P_FLOW,
    PLANT,
    PLATFORM,
    PUMP,
    TASK,
    approval,
    imported_project,
    proposal,
    requirements_of,
    store_model,
    write_approvals,
    write_store,
)
from model_builders import answer_own_names
from swcraft_tools import requirement_link_parts, requirement_links
from swcraft_tools.editing.read import RESPONSE_BUDGET_WIRE_BYTES
from swcraft_tools.link_identity import PROPOSED_KINDS, canonical_digest
from swcraft_tools.project import SwcraftProject, require_project
from swcraft_tools.requirement_link_parts import (
    _CHANGED,
    _HANDED_IN,
    _KINDS_NAMED,
    FAULT_LIMIT,
    GROUPS_SO_FAR_SHARE,
    PART_RULES,
    LinkAsk,
    PartBound,
    ProposeLinksRefusal,
    even_spread,
    propose_links,
)
from swcraft_tools.requirement_links import (
    APPROVALS_SUFFIX,
    PROPOSALS_SUFFIX,
    TOPIC_LENGTH,
    ApprovalsFile,
    document_stem,
    element_label,
    lock_name,
    read_proposals,
    store_directory,
)
from swcraft_tools.trace_address import address_order_key, id_order_key
from swcraft_tools.wire_unit import measure
from trace_models import cycle_needs, write_project

VALVE = {"kind": "swc", "owner": None, "name": "Valve"}
IDS = [f"PL-{number}" for number in range(1, 15)]
#: A part of four.
BOUND = PartBound(budget=RESPONSE_BUDGET_WIRE_BYTES, size=4)
#: The whole queue in one part.
WHOLE = PartBound(budget=RESPONSE_BUDGET_WIRE_BYTES, size=20)
PLANT_STEM = document_stem(PLANT)


def _need(identifier: str, content: str | None = None) -> dict[str, Any]:
    number = identifier.split("-")[1]
    text = content or f"The coolant unit {number} shall keep its flow within the limit {number}."
    return {"id": identifier, "title": f"Unit {number}", "content": text, "type": "req", "document": PLANT}


def _reimport(
    project: SwcraftProject,
    needs: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Import *needs* again into *project*, under a new baseline."""
    root = Path(project.resolved_project_root)
    source = root.parent / "again-needs.json"
    source.write_text(json.dumps(cycle_needs(*needs)), encoding="utf-8", newline="\n")
    manifest = root / "swcraft.yaml"
    answer_own_names(manifest, source)
    argv = ["import", "requirements", "--source", str(source), "--project", str(manifest), "--baseline", "Baseline-2"]
    code, out, err = run_swcraft(argv, monkeypatch, capsys)
    assert code == 0, out + err


def _redeliver(
    project: SwcraftProject,
    needs: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Import *needs* as the next delivery of the source the project was imported from: an id it lacks is removed."""
    root = Path(project.resolved_project_root)
    source = root.parent / f"{root.name}-needs" / "needs.json"
    source.write_text(json.dumps(cycle_needs(*needs, baseline="Baseline-2")), encoding="utf-8", newline="\n")
    argv = ["import", "requirements", "--source", str(source), "--project", str(root / "swcraft.yaml")]
    code, out, err = run_swcraft(argv, monkeypatch, capsys)
    assert code == 0 and "0 removed" not in out, out + err


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> SwcraftProject:
    """Fourteen requirements of one document; ``PL-1`` is linked in the model to ``Pump`` at its version."""
    return _linked_at_its_version(imported_project(tmp_path / "project", monkeypatch, capsys, needs=IMPORTED))


def _linked_at_its_version(project: SwcraftProject, *links: tuple[str, str]) -> SwcraftProject:
    """Return *project* with each component's ``<id>@1`` link of *links* at the id's version.

    With no *links*, ``Pump``'s ``PL-1``: the import raises a requirement it finds linked, so its link is older.
    """
    versions = requirements_of(project)
    for component, identifier in links or (("Pump", "PL-1"),):
        path = Path(project.resolved_model_root) / "swc" / "app" / f"{component}.yaml"
        current = f"{identifier}@{versions[identifier].version}"
        text = path.read_text(encoding="utf-8").replace(f"{identifier}@1", current)
        path.write_text(text, encoding="utf-8", newline="\n")
    return project


#: The fourteen requirements as the import delivers them.
IMPORTED = [_need(i) for i in IDS]


def _ask(project: SwcraftProject, bound: PartBound = BOUND, **ask: Any) -> dict[str, Any]:
    return propose_links(project, LinkAsk(document=PLANT, **ask), bound)


def _part_ids(answer: dict[str, Any]) -> list[str]:
    return [entry["id"] for entry in answer["part"]["requirements"]]


def _hand_in(answer: dict[str, Any], element: str = "swc:Pump", **changes: Any) -> dict[str, Any]:
    """A hand-in that answers every requirement of *answer*'s part in one group of *element*."""
    group = {"element": element, "requirements": _part_ids(answer), "reason": "it delivers the flow"}
    return {"token": answer["part"]["token"], "model": "unknown", "groups": [group], "unclear": [], **changes}


def _stored(project: SwcraftProject) -> Any:
    stored = read_proposals(project, PLANT_STEM)
    assert stored is not None
    return stored


def _approve(project: SwcraftProject, *approvals: dict[str, Any]) -> bytes:
    document = {
        "kind": "requirement-link-approvals",
        "formatVersion": 1,
        "document": PLANT,
        "approvals": list(approvals),
    }
    return write_approvals(project, ApprovalsFile.model_validate(document), None)


def _refusal(project: SwcraftProject, **ask: Any) -> ProposeLinksRefusal:
    with pytest.raises(ProposeLinksRefusal) as refused:
        _ask(project, **ask)
    return refused.value


# ---------------------------------------------------------------------------
# The spread and the part
# ---------------------------------------------------------------------------


class TestTheSpread:
    @pytest.mark.parametrize(("count", "size"), [(10, 3), (13, 4), (101, 50), (776, 100), (4000, 100)])
    def test_it_is_the_formula_and_never_starts_at_the_first(self, count: int, size: int) -> None:
        items = list(range(count))
        assert even_spread(items, size) == [(2 * i + 1) * count // (2 * size) for i in range(size)]
        assert even_spread(items, size)[0] != 0

    def test_fewer_than_the_size_are_taken_whole(self) -> None:
        assert even_spread(["a", "b"], 5) == ["a", "b"]
        assert even_spread(["a", "b"], 0) == []

    def test_the_first_part_is_the_spread_of_the_queue(self, project: SwcraftProject) -> None:
        answer = _ask(project)
        # PL-1 is linked in the model, so not in the queue.
        queue = sorted(IDS[1:], key=id_order_key)
        taken = [queue[(2 * i + 1) * len(queue) // (2 * BOUND.size)] for i in range(BOUND.size)]
        assert _part_ids(answer) == sorted(taken, key=id_order_key)
        assert answer["progress"] == {"proposed": 0, "total": 13}
        assert answer["groups_so_far"] == [] and answer["groups_more"] == 0

    def test_the_open_part_is_answered_again_with_its_token(self, project: SwcraftProject) -> None:
        first = _ask(project)
        data = _stored(project).data
        assert _ask(project) == first
        assert _stored(project).data == data

    def test_a_part_over_the_budget_is_made_smaller_never_cut(self, project: SwcraftProject) -> None:
        whole = _ask(project, PartBound(budget=RESPONSE_BUDGET_WIRE_BYTES, size=13))
        assert len(_part_ids(whole)) == 13
        (store_directory(project) / f"{PLANT_STEM}.proposals.json").unlink()
        budget = measure(whole) - 200
        smaller = _ask(project, PartBound(budget=budget, size=13))
        assert 1 <= len(_part_ids(smaller)) < 13
        assert measure(smaller) <= budget
        texts = {entry["id"]: entry["description"] for entry in whole["part"]["requirements"]}
        assert all(entry["description"] == texts[entry["id"]] for entry in smaller["part"]["requirements"])

    def test_the_elements_page_under_the_budget_and_chain_to_the_end(self, project: SwcraftProject) -> None:
        first = _ask(project, elements_after="")
        whole = [entry["label"] for entry in first["elements"]]
        assert "swc:Pump" in whole and "swc:Outside" not in whole and first["elements_next"] is None
        budget = measure({**first, "elements": first["elements"][:4]}) + 40
        labels, after, digests = [], "", set()
        while after is not None:
            page = _ask(project, PartBound(budget=budget), elements_after=after)
            assert measure(page) <= budget
            labels += [entry["label"] for entry in page["elements"]]
            digests.add(page["elements_digest"])
            after = page["elements_next"]
        assert labels == whole and digests == {first["elements_digest"]}
        assert not store_directory(project).exists()

    def test_an_unknown_cursor_and_an_unknown_document_are_refused(self, project: SwcraftProject) -> None:
        assert "swc:Nothing" in str(_refusal(project, elements_after="swc:Nothing"))
        with pytest.raises(ProposeLinksRefusal, match="Plant Spec"):
            propose_links(project, LinkAsk(document="Plant Spek"), BOUND)


# ---------------------------------------------------------------------------
# The hand-in's checks
# ---------------------------------------------------------------------------


def _faulty(answer: dict[str, Any]) -> list[tuple[str, Any, str]]:
    """One broken hand-in per fault: (name, hand-in, what its refusal names)."""
    ids = _part_ids(answer)
    good = _hand_in(answer)

    def groups(*members: dict[str, Any]) -> dict[str, Any]:
        return {**good, "groups": list(members)}

    def group(element: str, members: list[str], reason: str = "why") -> dict[str, Any]:
        return {"element": element, "requirements": members, "reason": reason}

    def unclear(*elements: str, **extra: Any) -> dict[str, Any]:
        candidates = [{"element": e, "reason": "maybe", **extra} for e in elements]
        return {**groups(group("swc:Pump", ids[1:])), "unclear": [{"requirement": ids[0], "candidates": candidates}]}

    last = f"groups/0/requirements/{len(ids)}"
    both = "(groups/0/requirements/0, groups/1/requirements/0)"
    twice = f"'{ids[0]}' stands twice in groups of swc:Pump {both}: name an element once for a requirement"
    lone_unclear = {"requirement": ids[0], "candidates": unclear("swc:Pump", "swc:Valve")["unclear"][0]["candidates"]}

    return [
        ("a missing id", groups(group("swc:Pump", ids[1:])), ids[0]),
        (
            "a missing id beside an id in two groups",
            groups(group("swc:Pump", ids[1:]), group("swc:Valve", ids[1:2])),
            ids[0],
        ),
        ("one element twice for an id", groups(group("swc:Pump", ids), group("swc:Pump", ids[:1])), twice),
        (
            "one element twice for an id under two topics",
            groups({**group("swc:Pump", ids), "topic": "Flow"}, {**group("swc:Pump", ids[:1]), "topic": "Limits"}),
            twice,
        ),
        (
            "none beside an element",
            groups(group("swc:Pump", ids), group("none", ids[:1])),
            f"'{ids[0]}' stands in a group of none and in a group of swc:Pump {both}: "
            "no element is an answer of its own",
        ),
        (
            "unclear beside a group",
            {**good, "groups": [group("swc:Pump", ids)], "unclear": [lone_unclear]},
            f"'{ids[0]}' is unclear and in a group (groups/0/requirements/0, unclear/0/requirement): "
            "unclear is an answer of its own",
        ),
        (
            "unclear twice",
            {**groups(group("swc:Pump", ids[1:])), "unclear": [lone_unclear, lone_unclear]},
            f"'{ids[0]}' is unclear twice (unclear/0/requirement, unclear/1/requirement): "
            "unclear is an answer of its own",
        ),
        ("an id outside the part", groups(group("swc:Pump", [*ids, "PL-99"])), "PL-99"),
        ("an unknown element", groups(group("swc:Pmp", ids)), "swc:Pump"),
        ("a stub", groups(group(f"swc:{OUTSIDE['name']}", ids)), "swc:Outside"),
        ("none among the candidates", unclear("swc:Pump", "none"), "unclear/0/candidates/1/element"),
        ("one candidate", unclear("swc:Pump"), "unclear/0/candidates"),
        ("one candidate twice", unclear("swc:Pump", "swc:Pump"), "unclear/0/candidates"),
        ("an empty reason", groups(group("swc:Pump", ids, reason="")), "groups/0/reason"),
        ("a reason of 301 characters", groups(group("swc:Pump", ids, reason="r" * 301)), "groups/0/reason"),
        ("no model", {**good, "model": ""}, "model"),
        ("a wrong token", {**good, "token": "0" * 32}, "token"),
        ("a key outside the format", {**good, "note": 1}, "note"),
        ("a hand-in that is no object", "every requirement to Pump", "the hand-in is no object"),
        ("groups that are no list", {**good, "groups": {"element": "swc:Pump"}}, "groups: a list of"),
        ("a group that is no object", groups(group("swc:Pump", ids), "swc:Pump"), "groups/1: an object"),
        ("unclear that is no list", {**good, "unclear": "none"}, "unclear: a list of"),
        ("an unclear entry that is no object", {**good, "unclear": [ids[0]]}, "unclear/0: an object"),
        ("candidates that are no list", {**unclear("swc:Pump"), "unclear": [{"requirement": ids[0]}]}, "candidates"),
        ("a group without requirements", groups({"element": "swc:Pump", "reason": "why"}), "groups/0/requirements"),
        ("a group of no requirement", groups(group("swc:Pump", [])), "groups/0/requirements"),
        ("requirements that are no list", groups(group("swc:Pump", ids[0])), "groups/0/requirements"),  # type: ignore[arg-type]
        ("an id that is no text", groups(group("swc:Pump", [*ids, 7])), last),  # type: ignore[list-item]
        ("an empty id", groups(group("swc:Pump", [*ids, ""])), last),
        ("a key outside a group", groups({**group("swc:Pump", ids), "note": 1}), "groups/0/note"),
        ("a key outside a candidate", unclear("swc:Pump", "swc:Valve", note=1), "unclear/0/candidates/0/note"),
        (
            "an unclear requirement that is no text",
            {
                **unclear("swc:Pump", "swc:Valve"),
                "unclear": [
                    {
                        "requirement": 5,
                        "candidates": [{"element": "swc:Pump", "reason": "a"}, {"element": "swc:Valve", "reason": "b"}],
                    }
                ],
            },
            "unclear/0/requirement",
        ),
        ("a reason of white space alone", groups(group("swc:Pump", ids, reason=" \t ")), "groups/0/reason"),
        ("a bidi override in a reason", groups(group("swc:Pump", ids, reason="it \u202edelivers")), "U+202E"),
        ("a zero-width space in the model", {**good, "model": "Some\u200bModel"}, "U+200B"),
        ("a lone surrogate in a reason", groups(group("swc:Pump", ids, reason="it \ud800 delivers")), "U+D800"),
        ("a model of white space alone", {**good, "model": "   "}, "model"),
    ]


class TestTheTeamFields:
    """A part shows each requirement's ``team_fields``: the team's type and the fields the answers keep, whole."""

    @staticmethod
    def _imported(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], **fields: str
    ) -> SwcraftProject:
        needs = [{**_need(identifier), **fields} for identifier in IDS]
        return imported_project(tmp_path / "team", monkeypatch, capsys, needs=needs, context=("safety_class", "notes"))

    def test_the_type_and_each_ticked_field_under_the_teams_names_and_no_other_field(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        project = self._imported(tmp_path, monkeypatch, capsys, safety_class="QM", reviewer="R. Doe")
        answer = _ask(project, WHOLE)
        entries = answer["part"]["requirements"]
        assert len(entries) == 13
        assert all(entry["team_fields"] == {"type": "req", "safety_class": "QM"} for entry in entries)
        assert all(list(entry) == ["id", "title", "description", "team_fields"] for entry in entries)
        assert "R. Doe" not in json.dumps(answer), "an unticked field reaches the part"

    def test_a_requirement_without_delivered_gives_no_team_fields(self, tmp_path: Path) -> None:
        model = store_model()
        model.requirement("PL-20", "Unit 20", "The coolant unit 20 shall keep its flow.", document=PLANT)
        manifest = write_project(model, tmp_path / "by-hand")
        entries = _ask(require_project(str(manifest)), WHOLE)["part"]["requirements"]
        assert entries == [
            {"id": "PL-20", "title": "Unit 20", "description": "The coolant unit 20 shall keep its flow."}
        ]

    def test_a_long_field_makes_the_part_smaller_and_is_never_cut(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        notes = "the unit's note " * 250
        project = self._imported(tmp_path, monkeypatch, capsys, notes=notes)
        whole = _ask(project, PartBound(budget=10 * RESPONSE_BUDGET_WIRE_BYTES, size=13))
        assert len(_part_ids(whole)) == 13
        (store_directory(project) / f"{PLANT_STEM}.proposals.json").unlink()
        budget = measure(whole) // 3
        smaller = _ask(project, PartBound(budget=budget, size=13))
        assert 1 < len(_part_ids(smaller)) < 13
        assert measure(smaller) <= budget
        assert all(entry["team_fields"]["notes"] == notes for entry in smaller["part"]["requirements"])

    def test_a_field_longer_than_the_budget_is_a_part_of_one_answered_whole(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        notes = "x" * 5000
        project = self._imported(tmp_path, monkeypatch, capsys, notes=notes)
        answer = _ask(project, PartBound(budget=2000, size=13))
        (entry,) = answer["part"]["requirements"]
        assert entry["team_fields"]["notes"] == notes
        assert measure(answer) > 2000


class TestTheHandInChecks:
    def test_each_fault_is_refused_and_the_part_stays_open(self, project: SwcraftProject) -> None:
        answer = _ask(project)
        data = _stored(project).data
        for name, hand_in, named in _faulty(answer):
            refusal = _refusal(project, hand_in=hand_in)
            assert any(named in fault for fault in refusal.faults), (name, refusal.faults)
            assert _stored(project).data == data, name
        assert _ask(project) == answer

    def test_every_fault_of_one_hand_in_is_named_at_once(self, project: SwcraftProject) -> None:
        answer = _ask(project)
        ids = _part_ids(answer)
        hand_in = {
            "token": answer["part"]["token"],
            "model": "",
            "groups": [{"element": "swc:Pmp", "requirements": [ids[0], ids[0], "PL-99"], "reason": ""}],
            "unclear": [{"requirement": ids[1], "candidates": [{"element": "none", "reason": "x"}]}],
        }
        faults = _refusal(project, hand_in=hand_in).faults
        for named in ("model", "groups/0/element", "groups/0/reason", "unclear/0/candidates", "PL-99", ids[2]):
            assert any(named in fault for fault in faults), (named, faults)
        assert any(f"'{ids[0]}' stands twice in groups of swc:Pmp" in fault for fault in faults), faults

    def test_no_refusal_names_where_the_project_is_stored(self, project: SwcraftProject) -> None:
        answer = _ask(project)
        root = Path(project.resolved_project_root)
        for _, hand_in, _ in _faulty(answer):
            text = str(_refusal(project, hand_in=hand_in))
            assert str(root) not in text and root.as_posix() not in text

    def test_a_good_hand_in_is_saved_in_one_write_and_the_next_part_answered(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        answer = _ask(project)
        renames: list[Any] = []
        real = os.replace

        def replace(source: Any, target: Any) -> None:
            renames.append(target)
            real(source, target)

        monkeypatch.setattr(os, "replace", replace)
        reply = _ask(project, hand_in=_hand_in(answer, model="Some Model"), client="Some Client")
        assert len(renames) == 1
        stored = _stored(project).content
        queue_ids = [identifier for identifier in _part_ids(answer) if identifier != "PL-1"]
        assert [entry.requirement for entry in stored.proposals] == queue_ids
        assert {entry.group.target.name for entry in stored.proposals} == {"Pump"}
        assert [(part.token, part.client, part.model) for part in stored.parts] == [
            (answer["part"]["token"], "Some Client", "Some Model")
        ]
        assert reply["handed_in"] == {"token": answer["part"]["token"], "requirements": len(_part_ids(answer))}
        assert reply["part"]["token"] == stored.openPart.token != answer["part"]["token"]
        assert not set(_part_ids(reply)) & set(_part_ids(answer))
        assert reply["progress"] == {"proposed": 4, "total": 13}
        assert reply["groups_so_far"][0]["element"] == "swc:Pump" and reply["groups_so_far"][0]["count"] == 4

    def test_the_answer_with_handed_in_fits_the_budget_at_its_edge(self, project: SwcraftProject) -> None:
        """At a budget one byte below the answer a hand-in gets at large, the next part is smaller and fits."""
        bound = PartBound(budget=RESPONSE_BUDGET_WIRE_BYTES, size=6)
        answer = _ask(project, bound)
        before = _stored(project).data
        large = _ask(project, bound, hand_in=_hand_in(answer))
        budget = measure(large) - 1
        assert measure({key: value for key, value in large.items() if key != "handed_in"}) <= budget, "the premise"
        (store_directory(project) / f"{PLANT_STEM}{PROPOSALS_SUFFIX}").write_bytes(before)
        edge = _ask(project, PartBound(budget=budget, size=6), hand_in=_hand_in(answer))
        assert edge["handed_in"] == large["handed_in"]
        assert measure(edge) <= budget
        assert 1 <= len(_part_ids(edge)) < len(_part_ids(large))

    def test_a_second_hand_in_of_the_token_is_refused(self, project: SwcraftProject) -> None:
        answer = _ask(project)
        _ask(project, hand_in=_hand_in(answer))
        data = _stored(project).data
        refusal = _refusal(project, hand_in=_hand_in(answer))
        assert refusal.faults == ("this part was handed in; ask for the next one",)
        assert _stored(project).data == data

    def test_an_unclear_answer_is_saved_with_its_candidates(self, project: SwcraftProject) -> None:
        answer = _ask(project)
        ids = _part_ids(answer)
        candidates = [{"element": "swc:Valve", "reason": "it limits"}, {"element": "port:Pump.pFlow", "reason": "flow"}]
        hand_in = {
            **_hand_in(answer),
            "groups": [{"element": "none", "requirements": ids[1:], "reason": "a heading"}],
            "unclear": [{"requirement": ids[0], "candidates": candidates}],
        }
        _ask(project, hand_in=hand_in)
        proposals = {entry.requirement: entry for entry in _stored(project).content.proposals}
        assert [candidate.target.name for candidate in proposals[ids[0]].unclear] == ["Valve", "pFlow"]
        assert proposals[ids[1]].group.target is None

    def test_done_when_nothing_remains(self, project: SwcraftProject) -> None:
        answer = _ask(project, WHOLE)
        reply = _ask(project, hand_in=_hand_in(answer))
        assert reply["done"] is True and "part" not in reply
        assert reply["progress"] == {"proposed": 13, "total": 13}
        data = _stored(project).data
        assert _ask(project)["done"] is True and _stored(project).data == data
        assert _stored(project).content.openPart is None

    def test_a_hand_in_with_no_part_open_is_refused(self, project: SwcraftProject) -> None:
        answer = _ask(project, WHOLE)
        _ask(project, hand_in=_hand_in(answer))
        data = _stored(project).data
        refusal = _refusal(project, hand_in={**_hand_in(answer), "token": "0" * 32})
        assert refusal.faults == ("no part of this document is open: ask for one, with no hand-in",)
        assert _stored(project).data == data

    def test_a_refusal_lists_the_first_faults_and_counts_the_rest(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        answer = _ask(project)
        unknown = [{"element": f"swc:Nothing{n}", "requirements": [f"X-{n}"], "reason": "r"} for n in range(300)]
        searched: list[str] = []
        real = difflib.get_close_matches

        def counted(word: str, possibilities: Sequence[str], n: int = 3, cutoff: float = 0.6) -> list[str]:
            searched.append(word)
            return real(word, possibilities, n, cutoff)

        monkeypatch.setattr(difflib, "get_close_matches", counted)
        faults = _refusal(project, hand_in={**_hand_in(answer), "groups": unknown}).faults
        assert len(faults) == FAULT_LIMIT + 1
        assert faults[-1].startswith("and ") and "more faults" in faults[-1]
        assert 0 < len(searched) <= FAULT_LIMIT, "the nearest labels are looked for only for the faults listed"


# ---------------------------------------------------------------------------
# The store: its files, its locks and a failed write
# ---------------------------------------------------------------------------


class TestTheRules:
    def test_every_part_states_each_rule_issued_answered_again_after_a_hand_in_and_over_the_budget(
        self, project: SwcraftProject
    ) -> None:
        """The rules are the answer's own, so a client that cuts the tool's description still reads them."""
        first = _ask(project)
        again = _ask(project)
        after = _ask(project, hand_in=_hand_in(first))
        over = _ask(project, PartBound(budget=1, size=4))
        for answer in (first, again, after, over):
            assert "part" in answer
            assert [rule for rule in PART_RULES if rule not in answer["next"]] == []

    def test_the_rules_name_every_answer_a_requirement_may_get_and_the_groups_so_far(
        self, project: SwcraftProject
    ) -> None:
        """Each protocol word the hand-in or the answer spells is a word of the rules, so none of their rules is lost.

        Not reached: which element the rules call obliged, which the person reading the rules judges.
        """
        answer = _ask(project)
        words = set(re.findall(r"[a-z_]+", " ".join(PART_RULES)))
        assert {requirement_links.NO_ELEMENT_LABEL, "unclear", "groups_so_far"} - words == set()
        assert "groups_so_far" in answer

    def test_the_rules_name_each_kind_the_ai_may_propose(self) -> None:
        """A kind the list holds is a word of the rules, a component by its word, so the rule of what to name stays."""
        words = set(re.findall(r"[a-z_]+", " ".join(PART_RULES)))
        assert {_KIND_WORDS.get(kind, kind) for kind in PROPOSED_KINDS} - words == set()


#: The word of a kind that differs from the kind's own: a ``swc`` is a component.
_KIND_WORDS = {"swc": "component"}
#: The kinds the AI may propose, and an element of three kinds it may not.
_PROPOSED = {"swc", "port", "runnable"}
_COMPOSITION = {"kind": "composition", "owner": None, "name": "Plant"}
_INTERFACE = {"kind": "interface", "owner": None, "name": "IFlow"}


class TestTheKinds:
    """The AI names a software component, or a port or a runnable of one, on a model that holds every kind."""

    def test_the_elements_are_the_components_their_ports_and_their_runnables(self, project: SwcraftProject) -> None:
        held = requirement_links.read_link_model(project, refused="the test").held
        assert {address.kind for address in held} > _PROPOSED | {"composition", "interface", "task"}, "the premise"
        page = _ask(project, elements_after="")
        assert page["elements_next"] is None
        expected = sorted((address for address in held if address.kind in _PROPOSED), key=address_order_key)
        assert [entry["label"] for entry in page["elements"]] == [element_label(address) for address in expected]

    @pytest.mark.parametrize("label", ["composition:Plant", "interface:IFlow", "task:Task10ms", "processor:Mcu"])
    def test_a_hand_in_naming_another_kind_is_refused_saying_what_it_may_name(
        self, project: SwcraftProject, label: str
    ) -> None:
        answer = _ask(project)
        ids = _part_ids(answer)
        unclear = [
            {
                "requirement": ids[0],
                "candidates": [{"element": label, "reason": "a"}, {"element": "swc:Pump", "reason": "b"}],
            }
        ]
        group = {"element": label, "requirements": ids[1:], "reason": "r"}
        hand_in = {**_hand_in(answer), "groups": [group], "unclear": unclear}
        faults = _refusal(project, hand_in=hand_in).faults
        assert [fault for fault in faults if label in fault] == [
            f"groups/0/element: {label} is no element of the list: {_KINDS_NAMED}",
            f"unclear/0/candidates/0/element: {label} is no element of the list: {_KINDS_NAMED}",
        ]

    def test_a_stored_proposal_naming_another_kind_is_proposed_again(self, project: SwcraftProject) -> None:
        write_store(
            project,
            PLANT,
            [],
            [
                proposal(project, "PL-2", group={"target": _COMPOSITION, "reason": "r"}),
                proposal(project, "PL-3", group={"target": _INTERFACE, "reason": "r"}),
                proposal(project, "PL-4", unclear=[{"target": PUMP, "reason": "a"}, {"target": TASK, "reason": "b"}]),
                proposal(project, "PL-5", group={"target": P_FLOW, "reason": "r"}),
            ],
        )
        answer = _ask(project, WHOLE)
        assert {"PL-2", "PL-3", "PL-4"} <= set(_part_ids(answer)) and "PL-5" not in _part_ids(answer)
        assert answer["progress"] == {"proposed": 1, "total": 13}
        assert [group["element"] for group in answer["groups_so_far"]] == ["port:Pump.pFlow"]


class TestSeveralGroups:
    def test_a_requirement_in_two_groups_is_saved_as_two_entries_and_counted_once(
        self, project: SwcraftProject
    ) -> None:
        answer = _ask(project)
        ids = _part_ids(answer)
        hand_in = {
            **_hand_in(answer),
            "groups": [
                {"element": "swc:Pump", "requirements": ids, "reason": "it delivers the flow"},
                {"element": "swc:Valve", "requirements": [ids[0]], "reason": "it limits the flow", "topic": "Limits"},
            ],
        }
        reply = _ask(project, hand_in=hand_in)
        stored = _stored(project).content
        entries = [
            (entry.group.target.name, entry.group.topic) for entry in stored.proposals if entry.requirement == ids[0]
        ]
        assert sorted(entries, key=str) == [("Pump", None), ("Valve", "Limits")]
        assert len(stored.proposals) == len(ids) + 1 and stored.parts[0].requirements == ids
        assert reply["handed_in"]["requirements"] == len(ids)
        assert reply["progress"] == {"proposed": 4, "total": 13}
        assert not set(_part_ids(reply)) & set(ids)
        assert [(group["element"], group["count"]) for group in reply["groups_so_far"]] == [
            ("swc:Pump", 4),
            ("swc:Valve", 1),
        ]

    def test_a_requirement_answered_again_in_one_group_keeps_no_entry_of_its_earlier_two(
        self, project: SwcraftProject
    ) -> None:
        write_store(
            project,
            PLANT,
            [],
            [
                proposal(project, "PL-2", group={"target": PUMP, "reason": "r"}),
                proposal(project, "PL-2", group={"target": GONE, "reason": "r"}),
            ],
        )
        answer = _ask(project, WHOLE)
        assert "PL-2" in _part_ids(answer)
        _ask(project, WHOLE, hand_in=_hand_in(answer, element="swc:Valve"))
        assert [
            entry.group.target.name for entry in _stored(project).content.proposals if entry.requirement == "PL-2"
        ] == ["Valve"]


@contextmanager
def _held(project: SwcraftProject, suffix: str) -> Iterator[Path]:
    """Hold the lock of the document's file of *suffix* as another writer would, a fresh file."""
    lock = requirement_links.ensure_store(project) / lock_name(PLANT_STEM, suffix)
    lock.write_bytes(b"")
    yield lock
    assert lock.is_file(), "a lock another writer holds stays"
    lock.unlink()


class TestTheStore:
    def test_an_unreadable_proposals_file_is_refused_and_kept(self, project: SwcraftProject) -> None:
        proposals = store_directory(project) / f"{PLANT_STEM}{PROPOSALS_SUFFIX}"
        _ask(project)
        proposals.write_bytes(b"{not json")
        (fault,) = _refusal(project).faults
        assert PLANT in fault and "proposals" in fault and "requirement-links/" not in fault, fault
        assert proposals.read_bytes() == b"{not json"

    def test_an_unreadable_approvals_file_is_refused_and_the_proposals_kept(self, project: SwcraftProject) -> None:
        answer = _ask(project)
        data = _stored(project).data
        (store_directory(project) / f"{PLANT_STEM}{APPROVALS_SUFFIX}").write_bytes(b"[]")
        (fault,) = _refusal(project, hand_in=_hand_in(answer)).faults
        assert PLANT in fault and "approvals" in fault and "requirement-links/" not in fault, fault
        assert _stored(project).data == data

    def test_a_proposals_file_naming_another_document_is_refused_and_kept(self, project: SwcraftProject) -> None:
        answer = _ask(project)
        proposals = store_directory(project) / f"{PLANT_STEM}{PROPOSALS_SUFFIX}"
        foreign = proposals.read_bytes().replace(json.dumps(PLANT).encode(), json.dumps("Other Spec").encode(), 1)
        proposals.write_bytes(foreign)
        (fault,) = _refusal(project, hand_in=_hand_in(answer)).faults
        assert PLANT in fault and "/document" in fault and "requirement-links/" not in fault, fault
        assert proposals.read_bytes() == foreign

    def test_the_two_files_have_two_locks(self) -> None:
        assert lock_name(PLANT_STEM, APPROVALS_SUFFIX) == lock_name(PLANT_STEM) == f".{PLANT_STEM}.lock"
        assert lock_name(PLANT_STEM, PROPOSALS_SUFFIX) == f".{PLANT_STEM}.proposals.lock"
        with pytest.raises(ValueError):
            lock_name(PLANT_STEM, ".other.json")

    def test_a_held_approvals_lock_does_not_refuse_a_hand_in(self, project: SwcraftProject) -> None:
        """The tab writing the person's approvals never refuses the agent's hand-in, nor the other way round."""
        answer = _ask(project)
        with _held(project, APPROVALS_SUFFIX):
            reply = _ask(project, hand_in=_hand_in(answer))
        assert reply["handed_in"]["token"] == answer["part"]["token"]
        assert [part.token for part in _stored(project).content.parts] == [answer["part"]["token"]]

    def test_a_held_proposals_lock_refuses_a_hand_in_naming_the_document_and_not_the_lock(
        self, project: SwcraftProject
    ) -> None:
        answer = _ask(project)
        data = _stored(project).data
        with _held(project, PROPOSALS_SUFFIX) as lock:
            (fault,) = _refusal(project, hand_in=_hand_in(answer)).faults
        assert PLANT in fault and "proposals" in fault, fault
        assert lock.name not in fault and ".lock" not in fault and "requirement-links/" not in fault, fault
        assert _stored(project).data == data

    def test_a_call_that_writes_nothing_takes_no_lock(self, project: SwcraftProject) -> None:
        """A re-ask of the open part, ``done`` and an elements page answer while another writer holds the lock."""
        answer = _ask(project, WHOLE)
        with _held(project, PROPOSALS_SUFFIX):
            assert _ask(project, WHOLE) == answer
            assert _ask(project, elements_after="")["elements"]
        _ask(project, hand_in=_hand_in(answer))
        with _held(project, PROPOSALS_SUFFIX):
            assert _ask(project)["done"] is True

    def test_a_failed_write_frees_the_lock_and_leaves_the_file(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        answer = _ask(project)
        data = _stored(project).data
        failed: list[Any] = []

        def replace(source: Any, target: Any) -> None:
            failed.append(target)
            raise OSError("injected rename failure")

        monkeypatch.setattr(os, "replace", replace)
        with pytest.raises(OSError, match="injected"):
            _ask(project, hand_in=_hand_in(answer))
        assert failed, "the write was reached"
        assert sorted(entry.name for entry in store_directory(project).iterdir()) == [
            ".gitignore",
            f"{PLANT_STEM}{PROPOSALS_SUFFIX}",
        ]
        assert _stored(project).data == data


# ---------------------------------------------------------------------------
# The topics
# ---------------------------------------------------------------------------


def _topical(answer: dict[str, Any], *groups: tuple[str, int | None, Any]) -> dict[str, Any]:
    """A hand-in answering *answer*'s part in *groups*: (element, how many of the remaining ids or all, topic)."""
    ids, handed = _part_ids(answer), []
    for element, count, topic in groups:
        taken, ids = (ids, []) if count is None else (ids[:count], ids[count:])
        group = {"element": element, "requirements": taken, "reason": "why"}
        handed.append(group if topic is None else {**group, "topic": topic})
    return {**_hand_in(answer), "groups": handed}


def _topics(project: SwcraftProject) -> dict[str, str | None]:
    return {entry.requirement: entry.group.topic for entry in _stored(project).content.proposals}


class TestTheJoiners:
    @pytest.mark.parametrize("field", ["topic", "model", "reason"])
    @pytest.mark.parametrize("joiner", ["\u200c", "\u200d"], ids=("zero-width non-joiner", "zero-width joiner"))
    def test_a_joiner_is_kept_in_every_text(self, project: SwcraftProject, field: str, joiner: str) -> None:
        answer = _ask(project)
        text = f"\u0645\u06cc{joiner}\u062e\u0648\u0627\u0647\u0645"
        hand_in = _topical(answer, ("swc:Pump", None, "Door lock"))
        if field == "model":
            hand_in["model"] = text
        else:
            hand_in["groups"][0][field] = text
        _ask(project, hand_in=hand_in)
        (saved,) = (
            {getattr(entry.group, field) for entry in _stored(project).content.proposals}
            if field != "model"
            else {part.model for part in _stored(project).content.parts}
        )
        assert saved == text

    @pytest.mark.parametrize("field", ["topic", "model", "reason"])
    def test_a_bidi_override_is_still_refused(self, project: SwcraftProject, field: str) -> None:
        answer = _ask(project)
        data = _stored(project).data
        hand_in = _topical(answer, ("swc:Pump", None, "Door lock"))
        if field == "model":
            hand_in["model"] = "Some\u202eModel"
        else:
            hand_in["groups"][0][field] = "Door\u202elock"
        faults = _refusal(project, hand_in=hand_in).faults
        assert any(fault.startswith(("model", "groups/0/")) and field in fault.split(":")[0] for fault in faults), (
            faults
        )
        assert _stored(project).data == data


class TestTheTopics:
    @pytest.mark.parametrize(
        "topic", ["t" * 61, "Door\nlock", "Door\u2028lock", "Door\tlock", "   ", 5, "Door\u202elock", "Door\ud800"]
    )
    def test_a_topic_not_of_one_line_of_1_to_60_characters_is_refused_naming_its_requirement(
        self, project: SwcraftProject, topic: Any
    ) -> None:
        answer = _ask(project)
        data = _stored(project).data
        first = _part_ids(answer)[0]
        faults = _refusal(project, hand_in=_topical(answer, ("swc:Pump", None, topic))).faults
        assert [fault for fault in faults if "groups/0/topic" in fault and f"'{first}'" in fault], faults
        assert _stored(project).data == data
        assert _ask(project) == answer

    @pytest.mark.parametrize(
        ("members", "named"),
        [(None, "this group"), ("PL-2", "this group"), (1, "'{0}'"), (3, "'{0}' and 2 more")],
        ids=("no requirements", "requirements no list", "one requirement", "three requirements"),
    )
    def test_a_refused_topic_names_its_group_by_its_first_requirement(
        self, project: SwcraftProject, members: Any, named: str
    ) -> None:
        answer = _ask(project)
        ids = _part_ids(answer)
        group: dict[str, Any] = {"element": "swc:Pump", "reason": "r", "topic": "x" * 61}
        if isinstance(members, int):
            group["requirements"] = ids[:members]
        elif members is not None:
            group["requirements"] = members
        faults = _refusal(project, hand_in={**_hand_in(answer), "groups": [group]}).faults
        (topic,) = [fault for fault in faults if fault.startswith("groups/0/topic")]
        assert topic.endswith(f"as the topic of {named.format(ids[0])}"), topic

    @pytest.mark.parametrize(
        ("handed", "saved"),
        [("t" * TOPIC_LENGTH, "t" * TOPIC_LENGTH), ("  Door " + " " * 70 + " lock  ", "Door lock")],
        ids=("as long as a topic may be", "longer before its white space is folded"),
    )
    def test_a_topic_of_one_line_of_up_to_60_characters_once_folded_is_saved_folded(
        self, project: SwcraftProject, handed: str, saved: str
    ) -> None:
        answer = _ask(project)
        _ask(project, hand_in=_topical(answer, ("swc:Pump", None, handed)))
        assert set(_topics(project).values()) == {saved}

    def test_one_folded_topic_on_two_elements_keeps_each_elements_spelling(self, project: SwcraftProject) -> None:
        first = _ask(project)
        second = _ask(project, hand_in=_topical(first, ("swc:Pump", None, "Door lock")))
        _ask(project, hand_in=_topical(second, ("swc:Valve", 2, "DOOR LOCK"), ("swc:Pump", None, "door lock")))
        stored = {entry.requirement: entry.group for entry in _stored(project).content.proposals}
        ids = _part_ids(second)
        assert [stored[identifier].topic for identifier in ids] == ["DOOR LOCK"] * 2 + ["Door lock"] * 2
        assert [stored[identifier].target.name for identifier in ids] == ["Valve"] * 2 + ["Pump"] * 2

    def test_two_new_spellings_of_one_topic_in_one_hand_in_keep_the_first_in_the_id_order(
        self, project: SwcraftProject
    ) -> None:
        answer = _ask(project)
        ids = _part_ids(answer)
        groups = [
            {"element": "swc:Pump", "requirements": ids[2:], "reason": "r", "topic": "door LOCK"},
            {"element": "swc:Pump", "requirements": ids[:2], "reason": "r", "topic": "Door lock"},
        ]
        _ask(project, hand_in={**_hand_in(answer), "groups": groups})
        assert set(_topics(project).values()) == {"Door lock"}, "the group of the first requirement in the id order"

    def test_a_part_without_topics_is_accepted_and_saves_none(self, project: SwcraftProject) -> None:
        reply = _ask(project, hand_in=_hand_in(_ask(project)))
        assert set(_topics(project).values()) == {None}
        assert b'"topic"' not in _stored(project).data
        assert all("topics" not in group and "topics_more" not in group for group in reply["groups_so_far"])

    def test_topics_are_joined_across_parts_with_case_and_white_space_folded(self, project: SwcraftProject) -> None:
        first = _ask(project)
        second = _ask(project, hand_in=_topical(first, ("swc:Pump", None, "  Door lock ")))
        third = _ask(
            project, hand_in=_topical(second, ("swc:Pump", 2, "  door  LOCK"), ("swc:Pump", None, "Door locks"))
        )
        saved = _topics(project)
        assert [saved[identifier] for identifier in _part_ids(first) if identifier != "PL-1"] == ["Door lock"] * 4
        assert [saved[identifier] for identifier in _part_ids(second)] == ["Door lock"] * 2 + ["Door locks"] * 2
        (pump,) = third["groups_so_far"]
        assert pump["topics"] == [{"topic": "Door lock", "count": 6}, {"topic": "Door locks", "count": 2}]
        assert pump["topics_more"] == 0

    def test_a_topic_named_other_is_saved_as_none_so_its_requirements_join_other(self, project: SwcraftProject) -> None:
        answer = _ask(project)
        _ask(project, hand_in=_topical(answer, ("swc:Pump", 2, "  OTHER "), ("swc:Pump", None, "Door lock")))
        ids, saved = _part_ids(answer), _topics(project)
        assert {saved[identifier] for identifier in ids[:2] if identifier in saved} == {None}
        assert {saved[identifier] for identifier in ids[2:] if identifier in saved} == {"Door lock"}
        assert b'"other"' not in _stored(project).data.lower()

    def test_a_topic_on_no_element_is_checked_and_not_kept(self, project: SwcraftProject) -> None:
        answer = _ask(project)
        faults = _refusal(project, hand_in=_topical(answer, ("none", None, "x" * 61))).faults
        assert [fault for fault in faults if fault.startswith("groups/0/topic")], faults
        _ask(project, hand_in=_topical(answer, ("none", None, "Headings")))
        assert set(_topics(project).values()) == {None}

    def test_the_groups_so_far_list_twelve_topics_an_element_and_count_the_rest(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        needs = [_need(f"PL-{number}") for number in range(1, 21)]
        project = imported_project(tmp_path / "topics", monkeypatch, capsys, needs=needs)
        topics = {"PL-2": "Zeta", "PL-3": "Zeta"} | {f"PL-{number}": f"T{number:02}" for number in range(4, 16)}
        proposals = [
            proposal(project, identifier, group={"target": PUMP, "reason": "r", "topic": topic})
            for identifier, topic in topics.items()
        ] + [
            proposal(project, f"PL-{number}", group={"target": VALVE, "reason": "r", "topic": f"Valve {number}"})
            for number in (16, 17)
        ]
        write_store(project, PLANT, [], proposals)
        pump, valve = _ask(project, WHOLE)["groups_so_far"]
        assert pump["topics"] == [{"topic": "Zeta", "count": 2}] + [
            {"topic": f"T{number:02}", "count": 1} for number in range(4, 15)
        ]
        assert (pump["count"], pump["topics_more"]) == (14, 1)
        assert valve["topics"] == [{"topic": "Valve 16", "count": 1}, {"topic": "Valve 17", "count": 1}]

        monkeypatch.setattr(requirement_link_parts, "TOPICS_SO_FAR_LIMIT", 5)
        pump, valve = _ask(project, WHOLE)["groups_so_far"]
        assert [entry["topic"] for entry in pump["topics"]] == ["Zeta", "T04", "T05", "T06", "T07"]
        assert (pump["topics_more"], valve["topics"], valve["topics_more"]) == (8, [], 2)


class TestTheGroupsSoFarBound:
    def test_past_their_share_of_the_budget_the_texts_go_then_the_topics_then_the_last_elements(
        self, project: SwcraftProject
    ) -> None:
        pump_topics = [
            proposal(project, f"PL-{n}", group={"target": PUMP, "reason": "r", "topic": f"Pump {n}"}) for n in (2, 3, 4)
        ]
        valve_topics = [
            proposal(project, f"PL-{n}", group={"target": VALVE, "reason": "r", "topic": "Valve"}) for n in (5, 6)
        ]
        write_store(project, PLANT, [], pump_topics + valve_topics)
        answer = _ask(project, PartBound(budget=RESPONSE_BUDGET_WIRE_BYTES, size=1))
        full, more = answer["groups_so_far"], answer["groups_more"]
        assert [group["element"] for group in full] == ["swc:Pump", "swc:Valve"] and more == 0
        pump, valve = full
        assert pump["texts"] and valve["texts"] and pump["topics"] and valve["topics"]
        bare_pump = {**pump, "texts": [], "topics": [], "topics_more": 3}
        bare_valve = {**valve, "texts": [], "topics": [], "topics_more": 1}
        steps = [
            [pump, {**valve, "texts": []}],
            [{**pump, "texts": []}, {**valve, "texts": []}],
            [{**pump, "texts": []}, bare_valve],
            [bare_pump, bare_valve],
            [bare_pump],
            [],
        ]
        assert measure(full) <= RESPONSE_BUDGET_WIRE_BYTES // GROUPS_SO_FAR_SHARE
        for step in steps:
            assert requirement_link_parts._fitted(list(full), measure(step), 0) == (step, 2 - len(step))

    def test_a_part_of_one_requirement_over_the_budget_shrinks_the_groups_so_far_before_it_goes_over(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The review's case: sixty elements' groups take their share, the one requirement left holds 50 000 characters.

        With the groups as their share leaves them the answer was 91 030 wire bytes against 80 000 here (the review
        measured 90 347), without them 51 075: they shrink, the texts first, until it fits, and the requirement's text
        stays whole.
        """
        project = _sixty_groups_and_a_long_one(tmp_path, monkeypatch, capsys)
        answer = _ask(project, LONE)
        assert _part_ids(answer) == [LONG]
        assert answer["part"]["requirements"][0]["description"] == LONG_TEXT
        assert measure(answer) <= LONE.budget
        bare = {**answer, "groups_so_far": [], "groups_more": 60}
        assert measure(bare) <= LONE.budget < measure(bare) + LONE.budget // GROUPS_SO_FAR_SHARE, "the premise"
        groups = answer["groups_so_far"]
        assert (len(groups), answer["groups_more"]) == (60, 0), "the texts go first, and these were enough"
        assert any(group["texts"] for group in groups) and not all(group["texts"] for group in groups)
        # Asked again with nothing changed, the part is fitted as when it was issued, never over the budget.
        again = _ask(project, LONE)
        assert json.dumps(again) == json.dumps(answer) and measure(again) <= LONE.budget

    def test_a_part_issued_by_a_hand_in_is_answered_again_without_its_handed_in(self, project: SwcraftProject) -> None:
        first = _ask(project)
        issued = _ask(project, hand_in=_hand_in(first))
        assert "handed_in" in issued, "the premise"
        again = _ask(project)
        assert json.dumps(again) == json.dumps({key: value for key, value in issued.items() if key != "handed_in"})

    def test_a_lone_part_issued_by_a_hand_in_keeps_more_texts_of_the_groups_so_far_when_answered_again(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Its ``handed_in`` bytes count when it is issued and not when it is answered again, nothing else changed."""
        short = "PL-243"
        project = _sixty_groups_and_a_long_one(tmp_path, monkeypatch, capsys, short)
        first = _ask(project, LONE)
        assert _part_ids(first) == [short], "the premise: the spread takes the short one first"
        issued = _ask(project, LONE, hand_in=_hand_in(first, element="swc:Unit01"))
        assert _part_ids(issued) == [LONG] and "handed_in" in issued and measure(issued) <= LONE.budget
        again = _ask(project, LONE)
        assert measure(again) <= LONE.budget
        moved = ("groups_so_far", "handed_in")
        assert {k: v for k, v in again.items() if k not in moved} == {k: v for k, v in issued.items() if k not in moved}
        before, after = issued["groups_so_far"], again["groups_so_far"]
        assert [group["element"] for group in after] == [group["element"] for group in before]
        assert [{**group, "texts": []} for group in after] == [{**group, "texts": []} for group in before]
        kept = [sum(1 for group in groups if group["texts"]) for groups in (before, after)]
        assert 0 < kept[0] < kept[1] < len(after)


#: A part of up to four requirements, under a budget a part of the long requirement alone exceeds: 80 000 wire bytes,
#: the figures of these cases, beside the 678 of the ``next`` text they were measured with, so a change of that text
#: moves no case's boundary.
LONE = PartBound(budget=80_000 - 678 + measure(requirement_link_parts._PART_NEXT), size=4)
#: The long requirement of :func:`_sixty_groups_and_a_long_one`, and its text.
LONG = "PL-242"
LONG_TEXT = ("The pump unit shall keep its flow within the limit. " * 1000)[:50_000]


def _sixty_groups_and_a_long_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *shorter: str
) -> SwcraftProject:
    """Return a project whose proposals group 240 requirements on sixty elements, each with a long topic.

    Left to propose are :data:`LONG` and each of *shorter*, a requirement of a short text.
    """
    units = [f"Unit{number:02d}" for number in range(1, 61)]
    model = store_model()
    for unit in units:
        model.component(unit)
    filler = " It shall keep the coolant flow of its circuit within the limit the plant specification gives."
    proposed = [f"PL-{number}" for number in range(2, 242)]
    needs = [
        _need("PL-1"),
        *(_need(i, f"Unit {i} text." + filler * 3) for i in proposed),
        _need(LONG, LONG_TEXT),
        *(_need(i) for i in shorter),
    ]
    project = imported_project(tmp_path / "groups", monkeypatch, capsys, needs=needs, model=model)
    topic = "The coolant flow of circuit {:03d}, kept within its plant limit"
    write_store(
        project,
        PLANT,
        [],
        [
            proposal(
                project,
                identifier,
                group={
                    "target": {"kind": "swc", "owner": None, "name": units[index % 60]},
                    "reason": "r",
                    "topic": topic.format(index)[:TOPIC_LENGTH],
                },
            )
            for index, identifier in enumerate(proposed)
        ],
    )
    return project


# ---------------------------------------------------------------------------
# What a hand-in saves
# ---------------------------------------------------------------------------


def _needs(document: str, prefix: str, count: int) -> list[dict[str, Any]]:
    return [{**_need(f"{prefix}-{number}"), "document": document} for number in range(1, count + 1)]


@pytest.fixture
def two_documents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> SwcraftProject:
    """Thirty-one requirements of the plant's document, ``PL-1`` linked, and four of the platform's."""
    needs = _needs(PLANT, "PL", 31) + _needs(PLATFORM, "PF", 4)
    return imported_project(tmp_path / "two", monkeypatch, capsys, needs=needs)


THIRTY = PartBound(budget=RESPONSE_BUDGET_WIRE_BYTES, size=30)
#: The keys of a proposal as a hand-in saves it: the issued requirement's, ``by`` and its answer.
_SAVED_KEYS = {"requirement", "version", "fingerprint", "context", "by"}


class TestWhatAHandInSaves:
    def test_a_part_of_thirty_saves_each_answer_as_handed_and_its_part_without_a_time(
        self, two_documents: SwcraftProject
    ) -> None:
        answer = _ask(two_documents, THIRTY)
        ids = _part_ids(answer)
        candidates = [{"element": "swc:Pump", "reason": "a"}, {"element": "swc:Valve", "reason": "b"}]
        hand_in = {
            **_hand_in(answer),
            "groups": [
                {"element": "swc:Pump", "requirements": ids[:10], "reason": "r"},
                {"element": "swc:Valve", "requirements": ids[:2], "reason": "r"},
                {"element": "none", "requirements": ids[10:20], "reason": "r"},
            ],
            "unclear": [{"requirement": identifier, "candidates": candidates} for identifier in ids[20:]],
        }
        _ask(two_documents, THIRTY, hand_in=hand_in)
        saved = json.loads((store_directory(two_documents) / f"{PLANT_STEM}{PROPOSALS_SUFFIX}").read_bytes())

        def answered(entry: dict[str, Any]) -> str:
            if "unclear" in entry:
                return "unclear"
            target = entry["group"]["target"]
            return "none" if target is None else target["name"]

        assert sorted((entry["requirement"], answered(entry)) for entry in saved["proposals"]) == sorted(
            [(identifier, "Pump") for identifier in ids[:10]]
            + [(identifier, "Valve") for identifier in ids[:2]]
            + [(identifier, "none") for identifier in ids[10:20]]
            + [(identifier, "unclear") for identifier in ids[20:]]
        )
        assert {frozenset(entry) - {"group", "unclear"} for entry in saved["proposals"]} == {frozenset(_SAVED_KEYS)}, (
            "every answer saved as handed, with no mark"
        )
        assert saved["parts"] == [
            {"token": answer["part"]["token"], "requirements": ids, "client": None, "model": "unknown"}
        ]

    def test_a_hand_in_reads_no_other_documents_store_file(
        self, two_documents: SwcraftProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The platform's two files and a copy whose name starts with a dot are unreadable; the hand-in saves."""
        answer = _ask(two_documents, THIRTY)
        store = store_directory(two_documents)
        others = [f"{document_stem(PLATFORM)}{suffix}" for suffix in (PROPOSALS_SUFFIX, APPROVALS_SUFFIX)]
        for name in [*others, f".previous{APPROVALS_SUFFIX}"]:
            (store / name).write_bytes(b"[]")
        read: list[str] = []
        real = Path.read_bytes

        def read_bytes(self: Path) -> bytes:
            if self.parent == store:
                read.append(self.name)
            return real(self)

        monkeypatch.setattr(Path, "read_bytes", read_bytes)
        reply = _ask(two_documents, THIRTY, hand_in=_hand_in(answer))
        assert reply["handed_in"]["token"] == answer["part"]["token"]
        assert read and set(read) <= {f"{PLANT_STEM}{PROPOSALS_SUFFIX}", f"{PLANT_STEM}{APPROVALS_SUFFIX}"}

    @pytest.mark.parametrize(
        ("suffix", "holder", "key", "value"),
        [
            (PROPOSALS_SUFFIX, (), "controls", []),
            (PROPOSALS_SUFFIX, ("proposals", 0), "check", "1" * 32),
            (PROPOSALS_SUFFIX, ("parts", 0), "at", "2026-12-27T09:00:00Z"),
            (APPROVALS_SUFFIX, (), "shown", ["PL-2"]),
            (APPROVALS_SUFFIX, ("approvals", 0), "kept", True),
        ],
        ids=["controls", "check", "at", "shown", "kept"],
    )
    def test_a_store_file_holding_a_key_this_format_does_not_hold_is_refused_naming_its_pointer_and_kept(
        self, project: SwcraftProject, suffix: str, holder: tuple[str | int, ...], key: str, value: Any
    ) -> None:
        """The reader's refusals are its own tests'; the tool names the pointer of one and leaves the file."""
        first = _ask(project)
        _ask(project, hand_in=_hand_in(first))
        _approve(project, approval(project, "PL-2", PUMP))
        path = store_directory(project) / f"{PLANT_STEM}{suffix}"
        document = json.loads(path.read_bytes())
        target = document
        for step in holder:
            target = target[step]
        target[key] = value
        path.write_text(json.dumps(document), encoding="utf-8", newline="\n")
        pointer = "".join(f"/{step}" for step in (*holder, key))
        before = path.read_bytes()
        (fault,) = _refusal(project).faults
        assert f"{pointer}:" in fault, fault
        assert path.read_bytes() == before


# ---------------------------------------------------------------------------
# The queue
# ---------------------------------------------------------------------------


class TestTheQueue:
    def test_a_changed_requirement_comes_back_with_the_fingerprint_of_its_issue(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        answer = _ask(project, WHOLE)
        issued = {entry.requirement: entry.fingerprint for entry in _stored(project).content.openPart.requirements}
        changed = [_need(i, "The coolant unit shall stop." if i == "PL-5" else None) for i in IDS]
        _reimport(project, changed, monkeypatch, capsys)
        reply = _ask(project, WHOLE, hand_in=_hand_in(answer))
        saved = {entry.requirement: entry for entry in _stored(project).content.proposals}
        assert saved["PL-5"].fingerprint == issued["PL-5"]
        assert _part_ids(reply) == ["PL-5"]
        assert reply["progress"] == {"proposed": 12, "total": 13}

    def test_a_reimport_with_only_a_new_baseline_puts_nothing_back(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        answer = _ask(project, WHOLE)
        _ask(project, hand_in=_hand_in(answer))
        _reimport(project, [_need(i) for i in IDS], monkeypatch, capsys)
        assert _ask(project)["done"] is True

    def test_a_requirement_approved_while_its_part_was_open_is_answered_and_dropped(
        self, project: SwcraftProject
    ) -> None:
        answer = _ask(project, PartBound(budget=RESPONSE_BUDGET_WIRE_BYTES, size=4))
        late = _part_ids(answer)[0]
        _approve(project, approval(project, late, VALVE))
        _ask(project, hand_in=_hand_in(answer))
        saved = {entry.requirement for entry in _stored(project).content.proposals}
        assert saved == set(_part_ids(answer)) - {late}

    def test_two_hand_ins_of_one_token_from_two_processes_save_exactly_one(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A second server process saves the part after this one checked its hand-in and before it took the lock.

        This one reads the file again under the lock, finds the part handed in and is told so; nothing it checked
        is saved.
        """
        answer = _ask(project)
        hand_in = _hand_in(answer)
        probe = (
            "import json, sys\n"
            "from swcraft_tools.project import require_project\n"
            "from swcraft_tools.editing.read import RESPONSE_BUDGET_WIRE_BYTES\n"
            "from swcraft_tools.requirement_link_parts import LinkAsk, PartBound, ProposeLinksRefusal, propose_links\n"
            "project = require_project(sys.argv[1])\n"
            "ask = LinkAsk(document=sys.argv[2], hand_in=json.loads(sys.argv[3]))\n"
            "try:\n"
            "    propose_links(project, ask, PartBound(budget=RESPONSE_BUDGET_WIRE_BYTES, size=4))\n"
            "    print('SAVED')\n"
            "except ProposeLinksRefusal as refused:\n"
            "    print('REFUSED', refused.faults)\n"
        )
        manifest = str(Path(project.resolved_project_root) / "swcraft.yaml")
        others: list[subprocess.CompletedProcess[str]] = []
        real = requirement_links.held_locks

        @contextmanager
        def the_other_first(directory: Path, files: Sequence[tuple[str, str]], suffix: str) -> Iterator[None]:
            if not others:
                argv = [sys.executable, "-c", probe, manifest, PLANT, json.dumps(hand_in)]
                others.append(subprocess.run(argv, capture_output=True, encoding="utf-8", check=False, timeout=300))
            with real(directory, files, suffix):
                yield

        monkeypatch.setattr(requirement_links, "held_locks", the_other_first)
        refusal = _refusal(project, hand_in=hand_in)
        (other,) = others
        assert other.stdout.strip() == "SAVED", other
        assert refusal.faults == (_HANDED_IN,)
        assert [part.token for part in _stored(project).content.parts] == [answer["part"]["token"]]

    def test_an_open_part_answered_again_shows_and_saves_todays_texts(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        answer = _ask(project, WHOLE)
        changed = [_need(i, "The coolant unit shall stop." if i == "PL-5" else None) for i in IDS]
        _reimport(project, changed, monkeypatch, capsys)
        again = _ask(project, WHOLE)
        assert again["part"]["token"] != answer["part"]["token"]
        shown = {entry["id"]: entry["description"] for entry in again["part"]["requirements"]}
        assert shown["PL-5"] == "The coolant unit shall stop."
        fingerprints = {e.requirement: e.fingerprint for e in _stored(project).content.openPart.requirements}
        reply = _ask(project, WHOLE, hand_in=_hand_in(again))
        saved = {entry.requirement: entry.fingerprint for entry in _stored(project).content.proposals}
        assert saved["PL-5"] == fingerprints["PL-5"]
        assert reply["done"] is True and reply["progress"] == {"proposed": 13, "total": 13}

    def test_a_hand_in_made_from_the_text_before_a_re_ask_is_refused_and_the_re_asked_part_saves(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Caller A reads the part, its text changes, caller B asks again: A's hand-in answers a text not shown now."""
        first = _ask(project, WHOLE)
        changed = [_need(i, "The coolant unit shall stop." if i == "PL-5" else None) for i in IDS]
        _reimport(project, changed, monkeypatch, capsys)
        again = _ask(project, WHOLE)
        assert again["part"]["token"] != first["part"]["token"]
        data = _stored(project).data
        refusal = _refusal(project, bound=WHOLE, hand_in=_hand_in(first))
        assert refusal.faults == (_CHANGED,)
        assert refusal.faults == ("this part changed since it was handed out; ask for it again, with no hand-in",)
        assert _stored(project).data == data
        reply = _ask(project, WHOLE, hand_in=_hand_in(again))
        assert reply["done"] is True and reply["handed_in"]["token"] == again["part"]["token"]

    def test_a_re_ask_with_nothing_changed_keeps_the_token_and_writes_nothing(
        self, project: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A re-import under a new baseline changes no text: the part is answered with its token, byte for byte."""
        first = _ask(project, WHOLE)
        data = _stored(project).data
        _reimport(project, [_need(i) for i in IDS], monkeypatch, capsys)
        assert _ask(project, WHOLE) == first
        assert _stored(project).data == data
        assert _ask(project, WHOLE, hand_in=_hand_in(first))["done"] is True

    @pytest.mark.parametrize(("bound", "left"), [(WHOLE, []), (BOUND, IDS[1:])], ids=("nothing left", "more left"))
    def test_a_part_whose_requirements_all_left_the_document_is_dropped_from_the_file(
        self,
        project: SwcraftProject,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        bound: PartBound,
        left: list[str],
    ) -> None:
        answer = _ask(project, bound)
        issued = set(_part_ids(answer))
        kept = [identifier for identifier in IDS if identifier == "PL-1" or identifier in left]
        _redeliver(project, [_need(i) for i in kept if i not in issued], monkeypatch, capsys)
        reply = _ask(project, bound)
        stored = _stored(project).content
        if left:
            assert reply["part"]["token"] == stored.openPart.token != answer["part"]["token"]
            assert not set(_part_ids(reply)) & issued
        else:
            assert reply["done"] is True and stored.openPart is None, "the void part is not left in the file"
        assert _refusal(project, hand_in=_hand_in(answer)).faults

    def test_a_proposal_naming_an_element_no_longer_held_is_proposed_again(self, project: SwcraftProject) -> None:
        write_store(
            project,
            PLANT,
            [],
            [
                proposal(project, "PL-2", group={"target": GONE, "reason": "r"}),
                proposal(project, "PL-3", unclear=[{"target": PUMP, "reason": "a"}, {"target": GONE, "reason": "b"}]),
                proposal(project, "PL-4", group={"target": PUMP, "reason": "r"}),
            ],
        )
        answer = _ask(project, WHOLE)
        assert {"PL-2", "PL-3"} <= set(_part_ids(answer)) and "PL-4" not in _part_ids(answer)
        assert answer["progress"] == {"proposed": 1, "total": 13}
        assert [group["element"] for group in answer["groups_so_far"]] == ["swc:Pump"]

    def test_an_element_removed_between_two_calls_puts_its_proposal_back_and_a_held_one_stays(
        self, project: SwcraftProject
    ) -> None:
        """The elements a proposal is checked against are the model's at each call, never an earlier call's."""
        write_store(
            project,
            PLANT,
            [],
            [
                proposal(project, "PL-2", group={"target": VALVE, "reason": "r"}),
                proposal(project, "PL-3", group={"target": PUMP, "reason": "r"}),
            ],
        )
        answer = _ask(project, WHOLE)
        assert not {"PL-2", "PL-3"} & set(_part_ids(answer))
        assert answer["progress"] == {"proposed": 2, "total": 13}
        assert sorted(group["element"] for group in answer["groups_so_far"]) == ["swc:Pump", "swc:Valve"]
        assert _ask(project, WHOLE, hand_in=_hand_in(answer))["done"] is True

        (Path(project.resolved_model_root) / "swc" / "app" / "Valve.yaml").unlink()
        again = _ask(project, WHOLE)
        assert _part_ids(again) == ["PL-2"]
        assert again["progress"] == {"proposed": 12, "total": 13}
        assert "swc:Valve" not in [group["element"] for group in again["groups_so_far"]]

    def test_an_element_removed_puts_the_whole_requirement_of_two_groups_back_and_it_counts_once(
        self, project: SwcraftProject
    ) -> None:
        write_store(
            project,
            PLANT,
            [],
            [
                proposal(project, "PL-2", group={"target": PUMP, "reason": "r"}),
                proposal(project, "PL-2", group={"target": VALVE, "reason": "r"}),
                proposal(project, "PL-3", group={"target": PUMP, "reason": "r"}),
            ],
        )
        answer = _ask(project, WHOLE)
        assert not {"PL-2", "PL-3"} & set(_part_ids(answer))
        assert answer["progress"] == {"proposed": 2, "total": 13}
        assert [(group["element"], group["count"]) for group in answer["groups_so_far"]] == [
            ("swc:Pump", 2),
            ("swc:Valve", 1),
        ]
        _ask(project, WHOLE, hand_in=_hand_in(answer))

        (Path(project.resolved_model_root) / "swc" / "app" / "Valve.yaml").unlink()
        again = _ask(project, WHOLE)
        assert _part_ids(again) == ["PL-2"]
        assert again["progress"] == {"proposed": 12, "total": 13}
        assert [(group["element"], group["count"]) for group in again["groups_so_far"]] == [("swc:Pump", 12)]

    def test_the_link_fingerprint_is_what_the_queue_compares(self, project: SwcraftProject) -> None:
        """A proposal written at another fingerprint is back in the queue; one at the current one is not."""
        stale = {
            **proposal(project, "PL-2", group={"target": PUMP, "reason": "r"}),
            "fingerprint": "sha256:" + "a" * 64,
        }
        current = proposal(project, "PL-3", group={"target": PUMP, "reason": "r"})
        write_store(project, PLANT, [], [stale, current])
        answer = _ask(project, WHOLE)
        assert "PL-2" in _part_ids(answer) and "PL-3" not in _part_ids(answer)
        assert answer["progress"] == {"proposed": 1, "total": 13}


# ---------------------------------------------------------------------------
# The team fields a proposal was made for
# ---------------------------------------------------------------------------


class TestTheContext:
    """A proposal stands for the team fields its part handed over: a re-import changing them proposes it again."""

    @staticmethod
    def _needs(**classes: str) -> list[dict[str, Any]]:
        """The fourteen needs, each with a safety class (``QM`` unless *classes* names it) and a note."""
        return [{**_need(i), "safety_class": classes.get(i.replace("-", "_"), "QM"), "notes": f"n {i}"} for i in IDS]

    @staticmethod
    def _again(
        project: SwcraftProject,
        needs: list[dict[str, Any]],
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        context: tuple[str, ...] | None = None,
    ) -> SwcraftProject:
        """Import *needs* again from the project's source file, the answers keeping *context* when given."""
        root = Path(project.resolved_project_root)
        source = root.parent / f"{root.name}-needs" / "needs.json"
        source.write_text(json.dumps(cycle_needs(*needs)), encoding="utf-8", newline="\n")
        manifest = root / "swcraft.yaml"
        if context is not None:
            answer_own_names(manifest, source, context=context)
        argv = ["import", "requirements", "--source", str(source), "--project", str(manifest)]
        code, out, err = run_swcraft(argv, monkeypatch, capsys)
        assert code == 0, out + err
        return require_project(str(manifest))

    @pytest.fixture
    def proposed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> SwcraftProject:
        """Every requirement proposed with its safety class kept beside its text, ``PL-4`` approved since."""
        project = imported_project(
            tmp_path / "team", monkeypatch, capsys, needs=self._needs(), context=("safety_class",)
        )
        _ask(project, WHOLE, hand_in=_hand_in(_ask(project, WHOLE)))
        _approve(project, approval(project, "PL-4", VALVE))
        assert _ask(project, WHOLE)["done"] is True
        return project

    def test_a_changed_kept_value_proposes_exactly_its_requirements_again(
        self, proposed: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        project = self._again(proposed, self._needs(PL_3="B", PL_4="B", PL_9="C"), monkeypatch, capsys)
        answer = _ask(project, WHOLE)
        assert _part_ids(answer) == ["PL-3", "PL-9"], "an approved requirement is never proposed again"
        assert answer["progress"] == {"proposed": 11, "total": 13}
        shown = {entry["id"]: entry["team_fields"]["safety_class"] for entry in answer["part"]["requirements"]}
        assert shown == {"PL-3": "B", "PL-9": "C"}

    def test_a_newly_kept_field_proposes_every_requirement_not_approved_again(
        self, proposed: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        project = self._again(proposed, self._needs(), monkeypatch, capsys, context=("safety_class", "notes"))
        answer = _ask(project, WHOLE)
        assert sorted(_part_ids(answer)) == sorted(set(IDS) - {"PL-1", "PL-4"})
        assert answer["progress"] == {"proposed": 1, "total": 13}
        assert all("notes" in entry["team_fields"] for entry in answer["part"]["requirements"])
        reply = _ask(project, WHOLE, hand_in=_hand_in(answer))
        assert reply["done"] is True and reply["progress"] == {"proposed": 13, "total": 13}

    def test_a_requirement_approved_in_one_group_of_two_is_not_asked_again_and_its_other_proposal_stays(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """An approval in one of two groups settles the requirement, while one approved in neither is asked again."""
        project = imported_project(
            tmp_path / "team", monkeypatch, capsys, needs=self._needs(), context=("safety_class",)
        )
        answer = _ask(project, WHOLE)
        hand_in = {
            **_hand_in(answer),
            "groups": [
                {"element": "swc:Pump", "requirements": _part_ids(answer), "reason": "it delivers the flow"},
                {"element": "swc:Valve", "requirements": ["PL-3", "PL-9"], "reason": "it limits the flow"},
            ],
        }
        assert _ask(project, WHOLE, hand_in=hand_in)["done"] is True
        _approve(project, approval(project, "PL-3", PUMP))
        project = self._again(project, self._needs(PL_3="B", PL_9="B"), monkeypatch, capsys)
        answer = _ask(project, WHOLE)
        assert _part_ids(answer) == ["PL-9"]
        assert answer["progress"] == {"proposed": 12, "total": 13}
        kept = [entry.group.target.name for entry in _stored(project).content.proposals if entry.requirement == "PL-3"]
        assert sorted(kept) == ["Pump", "Valve"]

    def test_the_same_file_imported_again_proposes_nothing_again(
        self, proposed: SwcraftProject, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        before = _stored(proposed).data
        project = self._again(proposed, self._needs(), monkeypatch, capsys, context=("safety_class",))
        answer = _ask(project, WHOLE)
        assert answer["done"] is True and answer["progress"] == {"proposed": 13, "total": 13}
        assert _stored(project).data == before

    def test_a_kept_value_changed_while_the_part_is_open_gives_a_new_token_and_refuses_the_old(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The model reads the team fields too: a hand-in made before they changed answers what it no longer sees."""
        project = imported_project(
            tmp_path / "team", monkeypatch, capsys, needs=self._needs(), context=("safety_class",)
        )
        first = _ask(project, WHOLE)
        project = self._again(project, self._needs(PL_3="B"), monkeypatch, capsys)
        again = _ask(project, WHOLE)
        assert again["part"]["token"] != first["part"]["token"]
        assert next(e for e in again["part"]["requirements"] if e["id"] == "PL-3")["team_fields"]["safety_class"] == "B"
        data = _stored(project).data
        assert _refusal(project, bound=WHOLE, hand_in=_hand_in(first)).faults == (_CHANGED,)
        assert _stored(project).data == data
        assert _ask(project, WHOLE, hand_in=_hand_in(again))["done"] is True

    def test_a_stored_proposal_without_a_context_fingerprint_is_proposed_again(self, project: SwcraftProject) -> None:
        bare = proposal(project, "PL-2", group={"target": PUMP, "reason": "r"})
        del bare["context"]
        write_store(project, PLANT, [], [bare, proposal(project, "PL-3", group={"target": PUMP, "reason": "r"})])
        answer = _ask(project, WHOLE)
        assert "PL-2" in _part_ids(answer) and "PL-3" not in _part_ids(answer)
        assert answer["progress"] == {"proposed": 1, "total": 13}

    def test_the_fingerprint_digests_the_parts_team_fields_and_the_link_view_gives_the_same(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The part's ``team_fields``, the open part's stored context and the link view's are one value."""
        needs = [{**need, "safety_class": "A" if need["id"] == "PL-5" else "QM"} for need in self._needs()]
        project = imported_project(tmp_path / "team", monkeypatch, capsys, needs=needs, context=("safety_class",))
        answer = _ask(project, WHOLE)
        stored = {entry.requirement: entry.context for entry in _stored(project).content.openPart.requirements}
        viewed = {entry["id"]: entry["context"] for entry in requirement_links.link_view(project)["requirements"]}
        for entry in answer["part"]["requirements"]:
            digest = canonical_digest([[name, value] for name, value in entry.get("team_fields", {}).items()])
            assert stored[entry["id"]] == viewed[entry["id"]] == digest
        assert len(set(stored.values())) == 2
