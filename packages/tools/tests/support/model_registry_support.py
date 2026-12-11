"""The field annotations, the ``merged`` registry fixture, the opened registry copy and its planted base type."""

from __future__ import annotations

import dataclasses
import typing
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict, TypeAdapter
from repo_paths import REPO_ROOT
from swcraft_tools.editing import registry as reg
from swcraft_tools.model_registry import ModelRegistry, production_registry
from swcraft_tools.yaml_load import load_yaml_document
from synthetic_support import merged_registry


@pytest.fixture
def merged() -> ModelRegistry:
    """A kernel registry over the merged contract and the merged binding."""
    return merged_registry()


FIELD_ANNOTATIONS = reg._PRODUCTION_FIELD_ANNOTATIONS


def _open_class(model: type[BaseModel]) -> type[BaseModel]:
    """Return a subclass of *model* that ignores an undeclared key instead of refusing it."""
    return type(model.__name__, (model,), {"model_config": ConfigDict(extra="ignore"), "__module__": model.__module__})


def _swapped(annotation: Any, old: type[BaseModel], new: type[BaseModel]) -> Any:
    """Return the layer's element annotation with the member *old* replaced by *new*."""
    if annotation is old:
        return new
    union, *metadata = typing.get_args(annotation)
    members = tuple(new if member is old else member for member in typing.get_args(union))
    return typing.Annotated[typing.Union[members], *metadata]  # noqa: UP007


def opened_registry(kind_name: str) -> ModelRegistry:
    """Return a copy of the shipped registry in which only the top-level kind *kind_name* accepts unknown keys.

    Raises:
        ValueError: *kind_name* is a member-only kind; its parent's field annotations would still name the closed class.
    """
    shipped = production_registry()
    kind = shipped.kind(kind_name)
    if kind.member_only:
        raise ValueError(f"{kind_name} is a member-only kind; opened_registry opens a top-level kind alone")
    opened = dataclasses.replace(kind, model=_open_class(kind.model))
    facts = shipped.layer(kind.layer)
    layer_facts = dataclasses.replace(
        facts,
        kinds=tuple(opened if each is kind else each for each in facts.kinds),
        element_annotation=_swapped(facts.element_annotation, kind.model, opened.model),
    )
    return dataclasses.replace(
        shipped,
        layers=tuple(layer_facts if each is facts else each for each in shipped.layers),
        _kinds={name: opened if each is kind else each for name, each in shipped.kinds.items()},
    )


def base_type_with_a_stray_key() -> tuple[Any, str]:
    """Return ``(element, text)``: the basic example's ``uint8_base`` with the key ``zz_undeclared`` planted.

    The element is loaded by ``opened_registry("base_type")``'s adapter; the shipped registry refuses the text.
    """
    path = REPO_ROOT / "examples" / "basic" / "model" / "data_types" / "base" / "uint8_base.yaml"
    text = path.read_text(encoding="utf-8") + "zz_undeclared: planted\n"
    adapter = TypeAdapter(opened_registry("base_type").layer("base_types").element_annotation)
    return adapter.validate_python(load_yaml_document(text)), text
