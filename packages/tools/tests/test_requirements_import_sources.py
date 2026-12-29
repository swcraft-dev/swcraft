"""Parents across sources: the links that follow a parent's version, the stubs' descriptions, and the import order.

The planner's cases build the model by hand, as ``test_requirements_import.py`` does, and hold the planned files in
full. The order oracle imports the two synthetic deliveries under
``fixtures/contracts/requirements-interchange/sources/`` through a real ``swcraft import requirements``, in both
orders, and compares the two models by requirement id and the answers block as a mapping: the version of a
requirement first held as a stub, and the ``@N`` naming it, are the only difference it allows.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest
from model_builders import need, needs_document, own_names, store_answers
from model_files import make_empty_model_root
from process_support import run_captured
from repo_paths import REPO_ROOT, REQUIREMENTS_INTERCHANGE_FIXTURES
from swcraft_tools.project import RequirementsImportAnswers, SourceAnswers
from swcraft_tools.requirements_import import (
    LINKS_UPDATED_SECTION,
    ImportPlan,
    RequirementsImportRefusal,
    apply_requirements_import,
    plan_requirements_import,
    render_report,
)
from swcraft_tools.requirements_interchange import SelectedNeeds, parse_needs_text
from swcraft_tools.requirements_sources import Placing, SourceAnswer
from swcraft_tools.yaml_load import load_yaml_document

SYS, SW = "sys", "sw"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return make_empty_model_root(tmp_path)


def put(root: Path, target: str, text: str) -> None:
    path = root / target
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def external(requirement_id: str, version: int = 1, *parents: str, source: str | None = SYS, text: str = "") -> str:
    """The file text of an external requirement as the import writes it from :func:`need`; *parents* its links."""
    lines = [
        f"id: {requirement_id}",
        f"title: Title of {requirement_id}",
        f"description: {text or f'Text of {requirement_id}.'}",
        "req_type: req",
        f"version: {version}",
        "source: external",
        *(["derived_from:", *(f"- {parent}" for parent in parents)] if parents else []),
        "baseline: SRS-1",
        "delivered:",
        "  type: req",
        *([] if source is None else [f"import_source: {source}"]),
    ]
    return "\n".join(lines) + "\n"


def architecture(requirement_id: str, *parents: str) -> str:
    lines = [
        f"id: {requirement_id}",
        f"title: Title of {requirement_id}",
        f"description: Text of {requirement_id}.",
        "req_type: req",
        "version: 1",
        "source: architecture",
        *(["derived_from:", *(f"- {parent}" for parent in parents)] if parents else []),
    ]
    return "\n".join(lines) + "\n"


def stub(requirement_id: str, *children: str, version: int = 1) -> str:
    return (
        f"id: {requirement_id}\n"
        f"title: {requirement_id}\n"
        f"description: Placeholder - named as a parent by {', '.join(children)}, not in the import.\n"
        "req_type: req\n"
        f"version: {version}\n"
        "source: external\n"
        "stub: true\n"
    )


def from_source(key: str, *items: dict[str, Any]) -> SelectedNeeds:
    """The delivery *items* answered as a new version of *key*, in a block holding :data:`SYS` and :data:`SW`."""
    text = json.dumps(needs_document(*items))
    (answers,) = own_names(text).sources.values()
    block = RequirementsImportAnswers(
        sources={name: answers if name == key else SourceAnswers() for name in sorted({SYS, SW, key})}
    )
    placing = Placing(answer=SourceAnswer("new version", key))
    return parse_needs_text(text, block, file_name="needs.json", placing=placing)


def tree(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted((root / "requirements").glob("*.yaml"), key=lambda path: path.as_posix())
    }


def planned(root: Path, selected: SelectedNeeds) -> ImportPlan:
    """Plan, and hold the planner to writing nothing."""
    before = tree(root)
    result = plan_requirements_import(root, selected)
    assert tree(root) == before
    return result


def applied(root: Path, selected: SelectedNeeds) -> tuple[ImportPlan, str]:
    result = planned(root, selected)
    apply_requirements_import(result)
    return result, render_report(result, dry_run=False)


def written(result: ImportPlan) -> dict[str, str]:
    return {entry.target: entry.text for entry in result.writes}


def section(report: str, title: str) -> list[str]:
    lines = report.splitlines()
    if f"{title}:" not in lines:
        return []
    entries = []
    for line in lines[lines.index(f"{title}:") + 1 :]:
        if not line.startswith("  "):
            break
        entries.append(line[2:])
    return entries


# ---------------------------------------------------------------------------
# A parent in another source
# ---------------------------------------------------------------------------


class TestAParentInAnotherSource:
    def test_a_parent_another_source_holds_is_named_at_its_version(self, root: Path) -> None:
        put(root, "requirements/SYS-1.yaml", external("SYS-1", 3))
        result = planned(root, from_source(SW, need("SW-1", derived_from=["SYS-1"])))
        assert written(result) == {"requirements/SW-1.yaml": external("SW-1", 1, "SYS-1@3", source=SW)}
        assert result.stubs == ()

    def test_a_parent_of_a_source_not_imported_yet_becomes_a_stub_at_version_1(self, root: Path) -> None:
        result = planned(root, from_source(SW, need("SW-1", derived_from=["SYS-9"])))
        assert written(result) == {
            "requirements/SW-1.yaml": external("SW-1", 1, "SYS-9@1", source=SW),
            "requirements/SYS-9.yaml": stub("SYS-9", "SW-1"),
        }

    def test_a_parent_s_new_version_is_followed_by_every_child_of_another_source_or_none_without_a_bump(
        self, root: Path
    ) -> None:
        put(root, "requirements/SYS-1.yaml", external("SYS-1", 1))
        put(root, "requirements/SW-1.yaml", external("SW-1", 4, "SYS-1@1", source=SW))
        put(root, "requirements/SW-2.yaml", external("SW-2", 2, "SYS-1@1", "SW-1@4", source=SW))
        put(root, "requirements/OLD-1.yaml", external("OLD-1", 1, "SYS-1@1", source=None))

        result, report = applied(root, from_source(SYS, need("SYS-1", content="Another text.")))

        assert tree(root) == {
            "requirements/OLD-1.yaml": external("OLD-1", 1, "SYS-1@2", source=None),
            "requirements/SW-1.yaml": external("SW-1", 4, "SYS-1@2", source=SW),
            "requirements/SW-2.yaml": external("SW-2", 2, "SYS-1@2", "SW-1@4", source=SW),
            "requirements/SYS-1.yaml": external("SYS-1", 2, text="Another text."),
        }
        assert section(report, LINKS_UPDATED_SECTION) == [
            "OLD-1 (SYS-1@1 → SYS-1@2)",
            "SW-1 (SYS-1@1 → SYS-1@2)",
            "SW-2 (SYS-1@1 → SYS-1@2)",
        ]
        assert result.links_needing_confirmation == ()
        assert [change.id for change in result.changed] == ["SYS-1"]

    def test_a_parent_filled_from_a_stub_is_followed(self, root: Path) -> None:
        put(root, "requirements/P.yaml", stub("P", "SW-1"))
        put(root, "requirements/SW-1.yaml", external("SW-1", 1, "P@1", source=SW))
        result, report = applied(root, from_source(SYS, need("P")))
        assert tree(root)["requirements/SW-1.yaml"] == external("SW-1", 1, "P@2", source=SW)
        assert section(report, LINKS_UPDATED_SECTION) == ["SW-1 (P@1 → P@2)"]

    def test_a_link_not_at_the_parent_s_version_before_the_run_is_not_rewritten(self, root: Path) -> None:
        # A link written ahead at the new version is confirmed once; one at the old version follows, and is
        # reported only as a link updated.
        put(root, "requirements/SYS-1.yaml", external("SYS-1", 1))
        put(root, "requirements/SYS-2.yaml", external("SYS-2", 1))
        put(root, "requirements/SW-1.yaml", external("SW-1", 1, "SYS-1@1", "SYS-2@2", source=SW))
        selected = from_source(SYS, need("SYS-1", content="New."), need("SYS-2", content="New."))
        result, report = applied(root, selected)
        assert tree(root)["requirements/SW-1.yaml"] == external("SW-1", 1, "SYS-1@2", "SYS-2@2", source=SW)
        assert result.links_updated == (("SW-1", (("SYS-1@1", "SYS-1@2"),)),)
        assert result.links_confirmed == ("Requirement 'SW-1' derives from 'SYS-2@2'",)
        assert result.links_needing_confirmation == ()

    def test_a_returning_id_rewrites_nothing_and_its_old_link_needs_confirmation(self, root: Path) -> None:
        # SW-1's link outlived SYS-1, removed by hand; the file brings SYS-1 back.
        put(root, "requirements/SYS-2.yaml", external("SYS-2", 1))
        put(root, "requirements/SW-1.yaml", external("SW-1", 1, "SYS-1@2", source=SW))

        result, report = applied(root, from_source(SYS, need("SYS-1"), need("SYS-2")))

        assert result.added == (("SYS-1", 3),)
        assert tree(root)["requirements/SW-1.yaml"] == external("SW-1", 1, "SYS-1@2", source=SW)
        assert result.links_updated == ()
        assert section(report, "Links now needing confirmation") == ["Requirement 'SW-1' derives from 'SYS-1@2'"]

    def test_an_architecture_requirement_s_link_is_not_rewritten_and_needs_confirmation(self, root: Path) -> None:
        put(root, "requirements/SYS-1.yaml", external("SYS-1", 1))
        put(root, "requirements/ARCH-1.yaml", architecture("ARCH-1", "SYS-1@1"))
        result, report = applied(root, from_source(SYS, need("SYS-1", content="Another text.")))
        assert tree(root)["requirements/ARCH-1.yaml"] == architecture("ARCH-1", "SYS-1@1")
        assert result.links_updated == ()
        assert section(report, "Links now needing confirmation") == ["Requirement 'ARCH-1' derives from 'SYS-1@1'"]

    def test_a_child_two_files_declare_whose_link_would_follow_is_refused(self, root: Path) -> None:
        put(root, "requirements/SYS-1.yaml", external("SYS-1", 1))
        put(root, "requirements/SW-1.yaml", external("SW-1", 1, "SYS-1@1", source=SW))
        put(root, "requirements/SW-1-copy.yaml", external("SW-1", 1, "SYS-1@1", source=SW))
        before = tree(root)
        with pytest.raises(RequirementsImportRefusal) as caught:
            plan_requirements_import(root, from_source(SYS, need("SYS-1", content="Another text.")))
        assert caught.value.problems == (
            "'SW-1' is declared by 2 files of the model (requirements/SW-1-copy.yaml, requirements/SW-1.yaml): the "
            "import would rewrite one and leave the other",
        )
        assert tree(root) == before

    def test_a_child_whose_link_follows_keeps_its_other_links_as_the_model_holds_them(self, root: Path) -> None:
        # A parent a surviving requirement of another source names always survives the run (as itself or a stub),
        # so the other link of a child that follows is never one to a removed requirement: it is read as held.
        put(root, "requirements/SYS-1.yaml", external("SYS-1", 1))
        put(root, "requirements/SYS-2.yaml", external("SYS-2", 1))
        put(root, "requirements/SW-1.yaml", external("SW-1", 1, "SYS-1@1", "SYS-2@1", source=SW))
        result, report = applied(root, from_source(SYS, need("SYS-1", content="New.")))
        assert tree(root)["requirements/SW-1.yaml"] == external("SW-1", 1, "SYS-1@2", "SYS-2@2", source=SW)
        assert tree(root)["requirements/SYS-2.yaml"] == stub("SYS-2", "SW-1", version=2)
        assert section(report, LINKS_UPDATED_SECTION) == ["SW-1 (SYS-1@1 → SYS-1@2, SYS-2@1 → SYS-2@2)"]
        assert (result.links_needing_confirmation, result.links_confirmed, result.links_dangling) == ((), (), ())


# ---------------------------------------------------------------------------
# The stubs' descriptions
# ---------------------------------------------------------------------------


class TestTheStubsDescriptions:
    @pytest.mark.parametrize("software_first", [True, False], ids=["software-first", "system-first"])
    def test_a_stub_names_the_children_of_both_sources_whatever_the_order(
        self, root: Path, software_first: bool
    ) -> None:
        software = from_source(SW, need("SW-1", derived_from=["P"]))
        system = from_source(SYS, need("SYS-2", derived_from=["P"]))
        reports = [
            applied(root, selected)[1] for selected in ((software, system) if software_first else (system, software))
        ]
        assert tree(root)["requirements/P.yaml"] == stub("P", "SW-1", "SYS-2")
        assert section(reports[1], "Stub descriptions updated") == ["P (v1), named by SW-1, SYS-2"]

    def test_a_stub_only_an_element_names_keeps_its_description(self, root: Path) -> None:
        put(root, "requirements/P.yaml", stub("P", "SW-1"))
        put(root, "swc/A.yaml", "name: A\ntype: application\nsatisfies:\n- P@1\n")
        result = planned(root, from_source(SW, need("SW-2")))
        assert written(result) == {"requirements/SW-2.yaml": external("SW-2", source=SW)}
        assert result.stubs_described == ()

    def test_a_stub_described_again_keeps_its_version(self, root: Path) -> None:
        put(root, "requirements/P.yaml", stub("P", "SW-1", version=3))
        put(root, "requirements/SW-1.yaml", external("SW-1", 1, "P@3", source=SW))
        result = planned(root, from_source(SYS, need("SYS-1", derived_from=["P"])))
        assert written(result)["requirements/P.yaml"] == stub("P", "SW-1", "SYS-1", version=3)
        assert written(result)["requirements/SYS-1.yaml"] == external("SYS-1", 1, "P@3")


# ---------------------------------------------------------------------------
# The order oracle
# ---------------------------------------------------------------------------

SOURCES = REQUIREMENTS_INTERCHANGE_FIXTURES / "sources"
SYSTEM, SOFTWARE = SOURCES / "system.json", SOURCES / "software.json"

_STATUS = {"status": {"approved": "kept", "open": "kept"}}

#: Both sources' answers, stored before either file is imported: each file is then the new version of the one
#: empty source recording its project, so either may come first without a question.
_BLOCK = RequirementsImportAnswers(
    sources={
        "system": SourceAnswers(
            project="Wiper system requirements",
            types={"sysreq": "requirement"},
            asil={"safety": {}},
            parent=["parent"],
            document=["docname"],
            status=_STATUS,
            context=["rev"],
        ),
        "software": SourceAnswers(
            project="Wiper software requirements",
            types={"swreq": "requirement", "test": "not imported"},
            asil={"safety": {}},
            parent=["parent"],
            document=["docname"],
            status=_STATUS,
            context=["rev"],
        ),
    }
)

#: The system requirements the software file names: held as stubs when the software file comes first.
_NAMED = {"WSYS_001", "WSYS_002"}


def _imported(tmp_path: Path, order: tuple[Path, ...]) -> Path:
    """A copy of ``examples/basic`` with both sources' answers, and *order*'s files imported into it; its manifest."""
    project = tmp_path / "-".join(path.stem for path in order)
    shutil.copytree(REPO_ROOT / "examples" / "basic", project, ignore=shutil.ignore_patterns("dist", "views"))
    manifest = project / "swcraft.yaml"
    store_answers(manifest, _BLOCK)
    env = {**os.environ, "PYTHONUTF8": "1"}
    for source in order:
        argv = [sys.executable, "-m", "swcraft_tools.cli", "import", "requirements", "--source", source]
        completed = run_captured([*argv, "--project", manifest], project, env=env)
        assert completed.returncode == 0, completed.stdout + completed.stderr
    return manifest


def _model(manifest: Path) -> dict[str, dict[str, Any]]:
    """Every requirement of the project by its id, as loaded."""
    loaded = (
        load_yaml_document(path.read_text(encoding="utf-8"))
        for path in (manifest.parent / "model" / "requirements").glob("*.yaml")
    )
    return {document["id"]: document for document in loaded}


def _block(manifest: Path) -> dict[str, Any]:
    loaded = load_yaml_document(manifest.read_text(encoding="utf-8"))
    return RequirementsImportAnswers.model_validate(loaded["requirements_import"]).model_dump(mode="json")


def _without_the_allowed_difference(model: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """*model* with the version of each requirement of :data:`_NAMED`, and the ``@N`` naming one, left out."""
    named = re.compile(rf"^({'|'.join(sorted(_NAMED))})@\d+$")
    return {
        requirement_id: {
            **{key: value for key, value in document.items() if not (key == "version" and requirement_id in _NAMED)},
            "derived_from": [named.sub(r"\1@*", member) for member in document.get("derived_from", [])],
        }
        for requirement_id, document in model.items()
    }


class TestTheImportOrder:
    def test_two_files_give_the_same_model_in_either_order_but_for_the_filled_stub_s_version(
        self, tmp_path: Path
    ) -> None:
        system_first = _imported(tmp_path, (SYSTEM, SOFTWARE))
        software_first = _imported(tmp_path, (SOFTWARE, SYSTEM))

        first, second = _model(system_first), _model(software_first)

        assert _without_the_allowed_difference(first) == _without_the_allowed_difference(second)
        assert _block(system_first) == _block(software_first)
        # The one difference: a requirement the other file named first was a placeholder, so it starts at 2.
        assert {rid: (first[rid]["version"], second[rid]["version"]) for rid in sorted(_NAMED)} == {
            "WSYS_001": (1, 2),
            "WSYS_002": (1, 2),
        }
        assert (first["WSW_002"]["derived_from"], second["WSW_002"]["derived_from"]) == (
            ["WSYS_001@1", "WSYS_002@1"],
            ["WSYS_001@2", "WSYS_002@2"],
        )
        # The allowed difference is consistent within each model: every link names its parent's version.
        for model in (first, second):
            assert {
                member: model[member.partition("@")[0]]["version"]
                for document in model.values()
                for member in document.get("derived_from", [])
            } == {
                member: int(member.partition("@")[2])
                for document in model.values()
                for member in document.get("derived_from", [])
            }
        assert first["WSYS_003"] == second["WSYS_003"]
        assert sorted(first) == [
            "REQ_EXAMPLE_001",
            "WSW_001",
            "WSW_002",
            "WSW_003",
            "WSYS_001",
            "WSYS_002",
            "WSYS_003",
        ]
