"""The component dump against the generic writer, the requirements and tasks it writes, and the requirement's fields."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError
from swcraft_tools.reader import read_requirements, read_tasks
from swcraft_tools.schema import Requirement, SWComponent, Task
from swcraft_tools.writer.elements import element_to_dict, write_element
from swcraft_tools.yaml_load import load_yaml_document

_ASIL_SWC_YAML = (
    "name: Guard\n"
    "type: application\n"
    "ports:\n"
    "- name: rSpeed\n"
    "  direction: require\n"
    "  interface: ISpeed\n"
    # A PORT field: an erasure one level deeper than `asil`, witnessed by every caller case.
    "  measures:\n"
    "    speed: End-to-end protection profile 4.\n"
    # The trace link on the port, the runnable and the component, each a field the serializer must keep.
    "  satisfies:\n"
    "  - REQ_PORT@1\n"
    "runnables:\n"
    "- name: GuardRun\n"
    "  events:\n"
    "  - type: timing\n"
    "    period: 0.01\n"
    "- name: Idle\n"
    "  events: []\n"
    "  satisfies:\n"
    "  - REQ_RUN@2\n"
    "asil: D\n"
    "satisfies:\n"
    "- REQ_001@1\n"
)

_ASIL_REQUIREMENT_YAML = (
    "id: REQ_001\n"
    "title: The guard limits torque\n"
    "description: The system shall limit torque.\n"
    "req_type: req\n"
    "version: 1\n"
    "source: architecture\n"
    "derived_from:\n"
    "- REQ_PARENT@3\n"
    "asil: D\n"
)

#: The same requirement with its provenance after `asil`: `revision` a string the
#: dumper quotes because it would read as a number.
_PROVENANCE_REQUIREMENT_YAML = _ASIL_REQUIREMENT_YAML + "document: SRS-Brakes\nbaseline: BL-7\nrevision: '1.3'\n"

#: The same requirement as a stub: `stub` after the provenance, written only when true.
_STUB_REQUIREMENT_YAML = _PROVENANCE_REQUIREMENT_YAML + "stub: true\n"

_COEXISTENCE = "The two components run in separate partitions with timing protection."


class TestTheWrittenComponentIsTheSerializersDocument:
    def test_a_fully_populated_component_is_written_as_the_serializer_dumps_it(self, tmp_path):
        """`element_to_dict`, which every write path dumps through, is what `write_element` writes.

        **Compared as text**: with `sort_keys=False` the key order is the file, and dict
        equality ignores order.
        """
        swc = SWComponent.model_validate(yaml.safe_load(_ASIL_SWC_YAML))
        root = tmp_path / "model"
        root.mkdir()
        write_element(str(root), "swc/body/Guard.yaml", swc)

        assert (root / "swc" / "body" / "Guard.yaml").read_text(encoding="utf-8") == yaml.safe_dump(
            element_to_dict(swc), sort_keys=False, allow_unicode=True
        )


class TestTheRequirementsProvenance:
    """`document`, `baseline` and `revision`, three optional strings.

    The writer carries them when set, in `model_fields` order after `asil`,
    and write the bytes of before when they are not: a requirement that records
    no provenance is byte-identical on disk. `revision` is a string, so an
    unquoted YAML integer is refused rather than coerced -- the source tool's
    `1.3` and `B` are revisions as much as `7` is.
    """

    def test_a_requirement_with_all_three_loads_them_as_written(self):
        requirement = Requirement.model_validate(yaml.safe_load(_PROVENANCE_REQUIREMENT_YAML))
        assert (requirement.document, requirement.baseline, requirement.revision) == ("SRS-Brakes", "BL-7", "1.3")

    @pytest.mark.parametrize("text", [_PROVENANCE_REQUIREMENT_YAML, _ASIL_REQUIREMENT_YAML])
    def test_the_writer_writes_the_file_back_byte_for_byte(self, tmp_path, text):
        """With the three, `revision: '1.3'` stays quoted; without them, the bytes are unchanged."""
        requirement = Requirement.model_validate(yaml.safe_load(text))
        root = tmp_path / "model"
        root.mkdir()
        write_element(str(root), "requirements/REQ_001.yaml", requirement)
        assert (root / "requirements" / "REQ_001.yaml").read_text(encoding="utf-8") == text

    def test_an_unset_provenance_writes_no_key(self):
        requirement = Requirement.model_validate(yaml.safe_load(_ASIL_REQUIREMENT_YAML))
        assert {"document", "baseline", "revision"}.isdisjoint(element_to_dict(requirement))

    @pytest.mark.parametrize(
        ("field", "value"),
        [("revision", 7), ("revision", 1.3), ("document", 12), ("baseline", True), ("baseline", ["BL-7"])],
    )
    def test_a_non_string_value_is_refused(self, field, value):
        """`revision: 7` unquoted is an integer to YAML, and a string field refuses it."""
        document = yaml.safe_load(_ASIL_REQUIREMENT_YAML)
        document[field] = value
        with pytest.raises(ValidationError, match=field):
            Requirement.model_validate(document)

    def test_an_empty_provenance_string_is_kept_and_written(self, tmp_path):
        """`document: ''` is a string like any other: loaded, kept, and written."""
        text = _ASIL_REQUIREMENT_YAML + "document: ''\n"
        requirement = Requirement.model_validate(yaml.safe_load(text))
        assert requirement.document == ""
        root = tmp_path / "model"
        root.mkdir()
        write_element(str(root), "requirements/REQ_001.yaml", requirement)
        assert (root / "requirements" / "REQ_001.yaml").read_text(encoding="utf-8") == text


class TestTheStubRequirement:
    """`stub`, a boolean written only when true (`omitAtDefault`).

    A stub is the placeholder the import creates for a parent `derived_from`
    names and nothing holds. The writer writes `stub: true` after the
    provenance, and a requirement whose `stub` is `false` -- stated or absent --
    writes the bytes of before, so no real requirement gains the key on a
    rewrite. The field is strict: a quoted `'true'` or an integer is refused, so a
    rewrite never turns `stub: 1` into `stub: true` or drops `stub: 0`. An unquoted
    `yes`, `on`, `no` or `off` is a boolean to YAML 1.1 itself and loads; the two
    reader-level tests pin both halves from YAML text.
    """

    def test_a_stub_loads_and_is_written_back_byte_for_byte(self, tmp_path):
        requirement = Requirement.model_validate(yaml.safe_load(_STUB_REQUIREMENT_YAML))
        assert requirement.stub is True
        root = tmp_path / "model"
        root.mkdir()
        write_element(str(root), "requirements/REQ_001.yaml", requirement)
        assert (root / "requirements" / "REQ_001.yaml").read_text(encoding="utf-8") == _STUB_REQUIREMENT_YAML

    @pytest.mark.parametrize("suffix", ["", "stub: false\n"], ids=["absent", "false"])
    def test_a_false_or_absent_stub_writes_the_bytes_of_before(self, tmp_path, suffix):
        requirement = Requirement.model_validate(yaml.safe_load(_PROVENANCE_REQUIREMENT_YAML + suffix))
        assert requirement.stub is False
        root = tmp_path / "model"
        root.mkdir()
        write_element(str(root), "requirements/REQ_001.yaml", requirement)
        assert (root / "requirements" / "REQ_001.yaml").read_text(encoding="utf-8") == _PROVENANCE_REQUIREMENT_YAML
        assert "stub" not in element_to_dict(requirement)

    @pytest.mark.parametrize("value", ["maybe", ["true"], {"stub": True}, 2, "true", "yes", "on", 1, "1", 0, "off"])
    def test_a_non_boolean_stub_is_refused(self, value):
        """Strict, like `version`: a spelling lax pydantic would read as a boolean is refused, not normalised."""
        document = yaml.safe_load(_PROVENANCE_REQUIREMENT_YAML)
        document["stub"] = value
        with pytest.raises(ValidationError, match="stub"):
            Requirement.model_validate(document)

    @pytest.mark.parametrize(
        ("spelling", "expected"),
        [("true", True), ("yes", True), ("on", True), ("false", False), ("no", False), ("off", False)],
    )
    def test_an_unquoted_yaml_boolean_spelling_loads_through_the_reader(self, tmp_path, spelling, expected):
        """What strict does not reach: libyaml (YAML 1.1) reads these as booleans before the model sees them."""
        assert load_yaml_document(f"stub: {spelling}\n") == {"stub": expected}
        root = _write_stub_requirement_text(tmp_path, f"stub: {spelling}\n")
        (requirement,) = read_requirements(str(root))
        assert requirement.stub is expected

    @pytest.mark.parametrize("spelling", ["'true'", "'yes'", '"on"', "'false'", "1", "0", "'1'"])
    def test_a_quoted_or_integer_stub_is_refused_through_the_reader(self, tmp_path, spelling):
        root = _write_stub_requirement_text(tmp_path, f"stub: {spelling}\n")
        with pytest.raises(ValueError, match="stub"):
            read_requirements(str(root))


def _write_stub_requirement_text(tmp_path: Path, stub_line: str) -> Path:
    """A model root whose one requirement is the provenance requirement plus *stub_line*, as YAML text."""
    root = tmp_path / "model"
    req_file = root / "requirements" / "REQ_001.yaml"
    req_file.parent.mkdir(parents=True)
    req_file.write_text(_PROVENANCE_REQUIREMENT_YAML + stub_line, encoding="utf-8", newline="\n")
    return root


class TestAFullyPopulatedTaskSurvivesTheGenericWriter:
    def test_a_fully_populated_task_reads_back_as_written(self, tmp_path):
        """`write_element` over a task with every field set off its default: the file is the text below and reads back.

        **Compared as text** as well: the key order is the file's, which the read-back equality cannot see.
        """
        task = Task.model_validate(
            {
                "name": "T",
                "period": 0.01,
                "priority": 5,
                "partition": "PARTITION0",
                "wcet": "500us",
                "description": "d",
                "runnables": [{"swc": "Guard", "runnable": "GuardRun", "uuid": "e1"}],
                "coexistence": _COEXISTENCE,
                "satisfies": ["REQ_TIMING@1"],
                "uuid": "t1",
            }
        )
        root = tmp_path / "model"
        root.mkdir()
        write_element(str(root), "tasks/T.yaml", task)

        assert task.model_fields_set == set(Task.model_fields), "a field the literal leaves at its default"
        assert (root / "tasks" / "T.yaml").read_text(encoding="utf-8") == (
            "name: T\n"
            "period: 0.01\n"
            "priority: 5\n"
            "partition: PARTITION0\n"
            "wcet: 500us\n"
            "description: d\n"
            "runnables:\n"
            "- swc: Guard\n"
            "  runnable: GuardRun\n"
            "  uuid: e1\n"
            f"coexistence: {_COEXISTENCE}\n"
            "satisfies:\n"
            "- REQ_TIMING@1\n"
            "uuid: t1\n"
        )
        assert read_tasks(str(root)) == [task]


# ---------------------------------------------------------------------------
# The instance selector
# ---------------------------------------------------------------------------


class TestTheInstanceSelectorSurvivesTheTaskAndSequenceWriters:
    def test_the_task_writer_writes_the_selector_the_entry_states_and_no_null(self):
        task = Task.model_validate(
            {
                "name": "T",
                "period": 0.01,
                "priority": 5,
                "partition": "P0",
                "runnables": [{"swc": "A", "runnable": "r"}, {"instance": "x/a", "runnable": "r"}],
            }
        )
        assert element_to_dict(task)["runnables"] == [
            {"swc": "A", "runnable": "r"},
            {"instance": "x/a", "runnable": "r"},
        ]
