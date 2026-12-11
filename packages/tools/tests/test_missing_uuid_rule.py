"""``rule:identity.missing-uuid``: a warning per element that, itself or a member, lacks the UUID its kind carries.

Every model is committed through the editing engine under ``fixed_uuids``, so every place holds a minted UUID. A
place without one is made by hand, as a file written before the field existed: the ``uuid:`` lines of the stored
file are removed, the engine never writes such a file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import validator_package
from engine_model import (
    application_component,
    commit_on_scaffold,
    create,
    float32_types,
    layer_of,
    requirement,
    sender_receiver,
    stored_path,
)
from fixed_uuids import without_uuid_lines
from swcraft_tools.cli import main
from swcraft_tools.diagnostics import Subject
from swcraft_tools.model_registry import production_registry
from swcraft_tools.validator import WARNING_RULES, ConsistencyResult, check_cross_layer_consistency
from swcraft_tools.validator.results import consistency_result
from swcraft_tools.writer.arxml_generation.document import generate_arxml

MISSING = "identity.missing-uuid"
GROUP = {"group": "body"}
TIMING = {"type": "timing", "period": 0.01}

#: The external component stub's reference pair: a component type declared outside the project.
_STUB = {
    "name": "Foreign",
    "type": "application",
    "group": "body",
    "external": True,
    "external_ref": "/Elsewhere/Foreign",
    "external_dest": "APPLICATION-SW-COMPONENT-TYPE",
    "ports": [{"name": "pIn", "direction": "require"}],
}

#: An interface stub and a type stub: kinds that declare no ``uuid``.
_INTERFACE_STUB = {
    "name": "IForeign",
    "kind": "external_interface",
    "external_ref": "/Elsewhere/IForeign",
    "external_dest": "SENDER-RECEIVER-INTERFACE",
}
_TYPE_STUB = {
    "name": "ForeignT",
    "kind": "external_type",
    "external_ref": "/Elsewhere/ForeignT",
    "external_dest": "IMPLEMENTATION-DATA-TYPE",
}


@pytest.fixture
def project(tmp_path: Path, fixed_uuids: list[str]) -> Path:
    """An engine-written model: a component with a port, a runnable and two events, an interface, a stub."""
    commit_on_scaffold(
        tmp_path / "model",
        *float32_types(),
        sender_receiver("ISpeed", "speed", "float32", "limit"),
        create(
            "swc",
            "Ctl",
            application_component(
                "Ctl",
                ports=[{"name": "pOut", "direction": "provide", "interface": "ISpeed"}],
                runnables=[{"name": "Run", "events": [dict(TIMING), {"type": "init"}]}],
            ),
        ),
        create("swc", "Foreign", dict(_STUB)),
        create(layer_of("external_interface"), "IForeign", dict(_INTERFACE_STUB)),
        create(layer_of("external_type"), "ForeignT", dict(_TYPE_STUB)),
        requirement("REQ-1", "Speed", "The speed is published."),
    )
    return tmp_path


def _strip(project: Path, layer: str, name: str, *, keep_first: bool = False, **placement: str) -> None:
    """Remove the ``uuid:`` lines of *name*'s stored file by hand; with *keep_first*, the element's own stays."""
    path = stored_path(project, layer, name, **placement)
    text = path.read_text(encoding="utf-8")
    if keep_first:
        own = next(line for line in text.splitlines(keepends=True) if line.startswith("uuid: "))
        stripped = without_uuid_lines(text) + own
    else:
        stripped = without_uuid_lines(text)
    assert stripped != text
    path.write_text(stripped, encoding="utf-8", newline="\n")


def _strip_own(project: Path, layer: str, name: str, **placement: str) -> None:
    """Remove only the element's own top-level ``uuid:`` line, by hand."""
    path = stored_path(project, layer, name, **placement)
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [line for line in lines if not line.startswith("uuid: ")]
    assert len(kept) == len(lines) - 1
    path.write_text("".join(kept), encoding="utf-8", newline="\n")


def _findings(project: Path) -> list[Any]:
    result = check_cross_layer_consistency(project / "model")
    assert all(record.rule != MISSING for record in result.records)
    return [record for record in result.warnings if record.rule == MISSING]


def test_an_engine_written_model_gives_no_finding(project: Path) -> None:
    assert _findings(project) == []


def test_the_rule_is_a_warning() -> None:
    assert MISSING in WARNING_RULES


def test_a_component_without_any_uuid_gives_one_finding_at_the_element_counting_every_place(project: Path) -> None:
    _strip(project, "swc", "Ctl", **GROUP)

    findings = _findings(project)

    assert [finding.subjects for finding in findings] == [(Subject("swc", "Ctl"),)]
    assert findings[0].severity == "warning"
    message = findings[0].message
    # The component, its port, its runnable and its two events.
    assert "Element 'Ctl' of layer `swc` is missing 5 UUIDs (the element itself and 4 of its members)" in message
    assert "swcraft uuid assign --element swc:Ctl" in message
    assert str(project) not in message
    assert ".yaml" not in message


def test_the_message_is_the_whole_sentence(project: Path) -> None:
    _strip(project, "swc", "Ctl", **GROUP)

    assert [finding.message for finding in _findings(project)] == [
        "Element 'Ctl' of layer `swc` is missing 5 UUIDs (the element itself and 4 of its members): a rename cannot "
        "keep its identity, and `swcraft generate test-tables` refuses a model whose rows need one. Run `swcraft uuid "
        "assign --element swc:Ctl` or the editor's Assign UUIDs; it gives each a fresh UUID and changes nothing else."
    ]


def test_a_member_alone_without_one_names_the_count_of_members(project: Path) -> None:
    _strip(project, "interfaces", "ISpeed", keep_first=True)

    findings = _findings(project)

    assert [finding.subjects for finding in findings] == [(Subject("interfaces", "ISpeed"),)]
    assert "is missing 2 UUIDs (2 of its members)" in findings[0].message


def test_the_element_alone_without_one(project: Path) -> None:
    _strip_own(project, layer_of("composition"), "Root")

    findings = _findings(project)

    assert [finding.subjects for finding in findings] == [(Subject(layer_of("composition"), "Root"),)]
    assert "is missing 1 UUID (the element itself)" in findings[0].message


def test_two_elements_give_two_findings(project: Path) -> None:
    _strip(project, "swc", "Ctl", **GROUP)
    _strip(project, "interfaces", "ISpeed")

    assert {finding.subjects for finding in _findings(project)} == {
        (Subject("swc", "Ctl"),),
        (Subject("interfaces", "ISpeed"),),
    }


def test_an_external_component_stub_without_uuids_warns_counting_its_ports(project: Path) -> None:
    _strip(project, "swc", "Foreign", **GROUP)

    findings = _findings(project)

    assert [finding.subjects for finding in findings] == [(Subject("swc", "Foreign"),)]
    assert "is missing 2 UUIDs (the element itself and 1 of its members)" in findings[0].message


def test_an_external_component_stub_holding_every_uuid_gives_no_finding(project: Path) -> None:
    text = stored_path(project, "swc", "Foreign", **GROUP).read_text(encoding="utf-8")
    assert text.count("uuid:") == 2

    assert _findings(project) == []


def test_an_interface_stub_and_a_type_stub_carry_none_and_are_not_judged(project: Path) -> None:
    for kind, name in (("external_interface", "IForeign"), ("external_type", "ForeignT")):
        assert "uuid:" not in stored_path(project, layer_of(kind), name).read_text(encoding="utf-8")
    assert _findings(project) == []


def test_the_layers_declaring_no_uuid_are_never_walked() -> None:
    declaring = production_registry().layers_declaring("uuid")
    for kind in ("requirement", "sequence", "processor"):
        assert layer_of(kind) not in declaring


def test_layers_and_kinds_that_declare_no_uuid_are_not_judged(project: Path) -> None:
    # The requirement, the processor and the base type's sibling layers hold no `uuid` key to miss: only the kinds
    # declaring the field are walked, so an engine-written model without them stays clean.
    for layer, name in ((layer_of("requirement"), "REQ-1"), (layer_of("processor"), "CPU")):
        assert "uuid:" not in stored_path(project, layer, name).read_text(encoding="utf-8")
    assert _findings(project) == []


def test_a_member_of_a_kind_declaring_no_uuid_is_not_counted(tmp_path: Path, fixed_uuids: list[str]) -> None:
    # A text table's entries are no Identifiable: the kind declares no `uuid`, so only the element itself counts.
    table = {"name": "Gear", "kind": "texttable", "entries": [{"name": "PARK", "value": 0}, {"name": "D", "value": 1}]}
    commit_on_scaffold(tmp_path / "model", create(layer_of("texttable"), "Gear", table))
    text = stored_path(tmp_path, layer_of("texttable"), "Gear").read_text(encoding="utf-8")
    assert text.count("uuid:") == 1
    assert _findings(tmp_path) == []

    _strip_own(tmp_path, layer_of("texttable"), "Gear")

    findings = _findings(tmp_path)
    assert [finding.subjects for finding in findings] == [(Subject(layer_of("texttable"), "Gear"),)]
    assert "is missing 1 UUID (the element itself)" in findings[0].message


def _run(project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *argv: str) -> tuple:
    monkeypatch.setattr("sys.argv", ["swcraft", *argv, "--project", str(project / "swcraft.yaml")])
    try:
        main()
        code = 0
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_check_model_and_validate_pass_and_the_arxml_is_written(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _strip(project, "swc", "Ctl", **GROUP)

    code, out, err = _run(project, monkeypatch, capsys, "check-model")
    assert code == 0
    assert "WARNING: Element 'Ctl' of layer `swc` is missing 5 UUIDs" in out + err

    output = project / "out" / "model.arxml"
    generate_arxml(str(project / "model"), str(output))
    assert output.is_file()

    code, out, err = _run(project, monkeypatch, capsys, "validate")
    assert code == 0, out + err


def test_the_assign_the_message_names_clears_the_finding(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _strip(project, "swc", "Ctl", **GROUP)

    code, _out, err = _run(project, monkeypatch, capsys, "uuid", "assign", "--element", "swc:Ctl")

    assert code == 0, err
    assert _findings(project) == []


def test_warnings_as_errors_refuses_the_model(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # REQ-1 is satisfied by nothing, a warning of its own: without it the model is warning-free, so the refusal
    # after the strip is this rule's alone.
    stored_path(project, layer_of("requirement"), "REQ-1").unlink()
    for command in ("check-model", "validate"):
        code, out, err = _run(project, monkeypatch, capsys, command, "--warnings-as-errors")
        assert code == 0, (command, out + err)

    _strip(project, "swc", "Ctl", **GROUP)

    for command in ("check-model", "validate"):
        code, out, err = _run(project, monkeypatch, capsys, command, "--warnings-as-errors")
        assert code == 1, (command, out + err)
        assert "Error: 1 warning(s) treated as errors (--warnings-as-errors)." in err
        assert "WARNING: Element 'Ctl' of layer `swc` is missing 5 UUIDs" in out + err


def _validated_arxml(project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> bytes:
    """Run ``swcraft validate`` and return the bytes of the one ARXML document it wrote."""
    code, out, err = _run(project, monkeypatch, capsys, "validate")
    assert code == 0, out + err
    written = [path for path in project.rglob("*.arxml") if not path.name.endswith("_old.arxml")]
    assert len(written) == 1, written
    return written[0].read_bytes()


def test_the_rule_writes_nothing_the_arxml_is_byte_identical_without_it(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """TOR-UUID-6: ``validate`` writes the same ARXML for a UUID-less model with the rule as shipped and patched out."""
    _strip(project, "swc", "Ctl", **GROUP)
    shipped = _validated_arxml(project, monkeypatch, capsys)

    reached: list[bool] = []

    def silent(_model: Any) -> ConsistencyResult:
        reached.append(True)
        return consistency_result([])

    validator_package.patch_everywhere(monkeypatch, "check_missing_uuids", silent)
    patched = _validated_arxml(project, monkeypatch, capsys)

    assert reached, "the patched rule was never called by the composer"
    assert patched == shipped


def test_the_generated_forms_and_the_packages_are_not_judged(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """On a model holding no UUID at all, the findings name exactly the model's elements of a ``uuid`` kind.

    The writer also emits forms of no kind (an internal behavior, an implementation) and packages, none with a
    UUID; none of them is a subject, and no subject lies outside the layers declaring the field.
    """
    document = _validated_arxml(project, monkeypatch, capsys)
    for tag in (b"<AR-PACKAGE>", b"<SWC-INTERNAL-BEHAVIOR>", b"<SWC-IMPLEMENTATION>"):
        assert tag in document
    for path in (project / "model").rglob("*.yaml"):
        text = path.read_text(encoding="utf-8")
        path.write_text(without_uuid_lines(text), encoding="utf-8", newline="\n")

    subjects = {subject for finding in _findings(project) for subject in finding.subjects}

    declaring = production_registry().layers_declaring("uuid")
    assert {subject.layer for subject in subjects} <= set(declaring)
    # Every element of a `uuid` kind the model holds, the root composition the scaffold wrote and the external
    # component stub included; nothing the writer generates.
    assert subjects == {
        Subject("swc", "Ctl"),
        Subject("swc", "Foreign"),
        Subject(layer_of("sender_receiver"), "ISpeed"),
        Subject(layer_of("composition"), "Root"),
        Subject(layer_of("base_type"), "float32_base"),
        Subject(layer_of("value_type"), "float32"),
    }
