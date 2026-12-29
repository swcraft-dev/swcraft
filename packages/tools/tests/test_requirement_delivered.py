"""A requirement's ``delivered`` and ``import_source``: what loads, what is refused, and what is written."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from swcraft_tools.model_state import parse_element
from swcraft_tools.schema import Requirement
from swcraft_tools.writer.elements import element_to_dict, write_element
from swcraft_tools.yaml_load import load_yaml_document

#: Every value kind a requirements tool may deliver, each written as the writer writes it.
_DELIVERED_TEXT = """\
id: SR_1
title: Brake request
description: The brake shall engage on request.
req_type: req
version: 2
source: external
delivered:
  type: SystemRequirement
  state: approved
  priority: 3
  weight: 0.5
  safety_relevant: true
  tags:
  - brake
  - 7
  - 1.5
  - false
import_source: brake-requirements
"""

_EXTERNAL = {"id": "SR_1", "title": "T", "description": "D", "version": 1, "source": "external"}


def _requirement(**fields: Any) -> Requirement:
    return Requirement.model_validate({**_EXTERNAL, **fields})


def test_a_file_with_delivered_loads_and_writes_back_byte_for_byte(tmp_path: Path) -> None:
    target = tmp_path / "requirements" / "SR_1.yaml"
    target.parent.mkdir()
    target.write_text(_DELIVERED_TEXT, encoding="utf-8", newline="\n")

    requirement = parse_element(target, "requirement", Requirement.model_validate, tmp_path)
    assert requirement.delivered == {
        "type": "SystemRequirement",
        "state": "approved",
        "priority": 3,
        "weight": 0.5,
        "safety_relevant": True,
        "tags": ["brake", 7, 1.5, False],
    }
    assert type(requirement.delivered["safety_relevant"]) is bool
    assert type(requirement.delivered["priority"]) is int
    assert requirement.import_source == "brake-requirements"

    write_element(str(tmp_path), "requirements/SR_1.yaml", requirement)
    assert target.read_bytes() == _DELIVERED_TEXT.encode("utf-8")


@pytest.mark.parametrize(
    "delivered",
    [
        pytest.param({"owner": {"team": "brakes"}}, id="an-object"),
        pytest.param({"tags": [["brake"]]}, id="a-nested-list"),
        pytest.param({"tags": [{"a": 1}]}, id="an-object-in-a-list"),
        pytest.param({"owner": None}, id="a-null"),
        pytest.param({"owner\ud800": "brakes"}, id="a-lone-surrogate-in-a-key"),
        pytest.param({"owner": "brakes\udfff"}, id="a-lone-surrogate-in-a-value"),
        pytest.param({"tags": ["brake", "\ud800"]}, id="a-lone-surrogate-in-a-list-item"),
    ],
)
def test_a_value_no_requirements_tool_field_holds_is_refused(delivered: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _requirement(delivered=delivered)


def test_a_lone_surrogate_is_refused_naming_the_key() -> None:
    with pytest.raises(ValidationError, match="'owner'"):
        _requirement(delivered={"owner": "brakes\ud800"})


def test_a_yaml_date_is_refused() -> None:
    document = load_yaml_document(_DELIVERED_TEXT.replace("  state: approved\n", "  due: 2026-12-25\n"))
    with pytest.raises(ValidationError, match="due"):
        Requirement.model_validate(document)


def test_an_empty_delivered_and_a_null_import_source_are_not_written() -> None:
    written = element_to_dict(_requirement(delivered={}, import_source=None))
    assert "delivered" not in written
    assert "import_source" not in written


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"source": "architecture"}, id="an-architecture-requirement"),
        pytest.param({"stub": True}, id="a-stub"),
    ],
)
def test_import_source_is_refused_where_no_import_writes_from_a_source(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="'SR_1'.*import_source"):
        _requirement(import_source="brake-requirements", **fields)
    assert _requirement(**fields).import_source is None
