"""``discover`` lists ``uuid`` on exactly the kinds the model contract declares it on.

The expected sets are read from ``model-contract.json`` through :func:`swcraft_tools.contract.load_contract`, the
shipped declaration, not from the registry ``discover`` itself projects, and the answers are read over the wire.

What it does not reach: whether a consumer reads the field, and any form of the answer other than the project-wide
``summary`` and the per-layer ``full``.
"""

from __future__ import annotations

from typing import Any

import pytest
from protocol_client import call
from swcraft_tools.contract import load_contract

UUID = "uuid"

Kind = tuple[str, str]


def _contract_kinds() -> dict[Kind, bool]:
    """Every declared ``(layer, kind)``, mapped to whether it declares a ``uuid`` field."""
    return {
        (layer["name"], kind["kind"]): any(field["name"] == UUID for field in kind["fields"])
        for layer in load_contract()["layers"]
        for kind in layer["kinds"]
    }


def _listed_kinds(answer: dict[str, Any]) -> dict[Kind, bool]:
    """Every ``(layer, kind)`` a ``discover`` answer lists, mapped to whether it lists ``uuid``."""
    return {
        (layer["layer"], kind["kind"]): any(field["name"] == UUID for field in kind["fields"])
        for layer in answer["layers"]
        for kind in layer["element_kinds"]
    }


def test_the_contract_declares_uuid_on_some_kinds_and_not_on_others() -> None:
    declared = _contract_kinds()
    carrying = {kind for kind, has in declared.items() if has}
    assert carrying, "non-vacuous: some kind declares uuid"
    assert set(declared) - carrying, "non-vacuous: some kind declares no uuid"
    assert ("interfaces", "external_interface") in set(declared) - carrying
    assert ("implementation_types", "external_type") in set(declared) - carrying


def test_the_summary_lists_uuid_exactly_on_the_kinds_that_declare_it() -> None:
    answer, _texts = call("discover", form="summary")
    assert _listed_kinds(answer) == _contract_kinds()


@pytest.mark.parametrize("layer", [layer["name"] for layer in load_contract()["layers"]])
def test_each_layers_full_form_lists_uuid_exactly_on_the_kinds_that_declare_it(layer: str) -> None:
    answer, _texts = call("discover", layer=layer, form="full")
    expected = {kind: has for kind, has in _contract_kinds().items() if kind[0] == layer}
    assert expected, f"non-vacuous: the contract declares kinds at {layer}"
    assert _listed_kinds(answer) == expected
