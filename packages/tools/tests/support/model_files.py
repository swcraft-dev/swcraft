"""Model trees and element files: the layer directories, element paths, YAML writers and the differ's schema walk."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path
from types import UnionType
from typing import Any, Union, get_args, get_origin, get_type_hints

import yaml
from pydantic import BaseModel
from swcraft_tools.differ import _model_members
from swcraft_tools.model_registry import (
    LayerFacts,
    ModelRegistry,
    current_registry,
    longest_directory_match,
    production_registry,
)
from swcraft_tools.reader import find_element_file
from swcraft_tools.snapshot import ModelSnapshot
from swcraft_tools.yaml_load import load_yaml_document

# ---------------------------------------------------------------------------
# The layer vocabulary, read off the kernel registry: each helper delegates to
# `production_registry()`, so a new layer, a renamed directory or a second
# nesting layer reaches every fixture with no edit here.
# ---------------------------------------------------------------------------


def layer_directories(*, required_only: bool = False) -> tuple[str, ...]:
    """Every declared layer's storage directory, in contract order.

    ``required_only`` drops the optional layers -- today none; kept because optionality is a contract
    fact a later layer may carry again.
    """
    return tuple(
        facts.storage.directory for facts in production_registry().layers if not (required_only and facts.optional)
    )


def arxml_layer_directories() -> tuple[str, ...]:
    """The directories ``generate_arxml()`` reads, by ``layerDecl.arxmlBound``."""
    return tuple(facts.storage.directory for facts in production_registry().layers if facts.arxml_bound)


def layer_for_directory(directory: str, registry: ModelRegistry) -> LayerFacts:
    """The one layer of *registry* stored under *directory*; an unknown directory is a test defect."""
    (layer,) = [layer for layer in registry.layers if layer.storage.directory == directory]
    return layer


def layer_for_path(relative_path: str, registry: ModelRegistry) -> LayerFacts:
    """The layer of *registry* whose directory holds the model-root-relative *relative_path*.

    The longest declared directory that prefixes the path (:func:`longest_directory_match`): a layer's
    directory may have two segments, so a first segment alone does not name the layer. A path no
    directory holds is a test defect.
    """
    match = longest_directory_match((layer.storage.directory for layer in registry.layers), relative_path)
    assert match is not None, f"no layer directory holds {relative_path!r}"
    return layer_for_directory(match[0], registry)


def element_path(model_root: Path | str, layer: str, identity: str, **placement: str) -> Path:
    """Where one element of *layer* is stored, composed by the registry.

    ``placement`` carries the nesting layer's directory component --
    ``element_path(root, "swc", "FooSWC", group="sensors")``. A flat layer takes
    none, and a nesting layer with none raises rather than composing a path the
    reader would not find.
    """
    return Path(model_root) / production_registry().compose_path(layer, identity, placement or None)


# ---------------------------------------------------------------------------
# One element file, its directory derived from the registry by the payload's
# `kind` (every kind belongs to one layer) or an explicit `layer`.
#
# What they do not reach: a file whose name is not its element's storage name
# is still composed from the stem the caller passes, a malformed file without a
# `kind` cannot be routed by kind, and a test whose subject is a directory itself
# spells it on purpose.
# ---------------------------------------------------------------------------


def model_element_storage_name(name: str, *, kind: str | None = None, layer: str | None = None) -> str:
    """The model-root-relative file of element *name*, in the layer of *kind* or in *layer*.

    Exactly one of the two is named: *kind* is a payload's ``kind`` value, which
    the registry answers with the layer that declares it; *layer* names the
    layer directly. *name* is the file's stem -- the element's storage name, or
    any other stem a test means to write -- and is not validated.
    """
    if (kind is None) == (layer is None):
        raise TypeError("name exactly one of kind= and layer=")
    registry = current_registry()
    if layer is None:
        if kind not in registry.kinds:
            raise ValueError(f"no layer declares the kind {kind!r}")
        layer = registry.kind(kind).layer
    return registry.compose_path(layer, name)


def model_element_path(model_root: Path | str, name: str, *, kind: str | None = None, layer: str | None = None) -> Path:
    """The file of element *name* under *model_root*: :func:`model_element_storage_name` joined to the root."""
    return Path(model_root) / model_element_storage_name(name, kind=kind, layer=layer)


def write_model_element(model_root: Path | str, payload: dict, *, layer: str | None = None) -> Path:
    """Write *payload* as the YAML file of its element and return the file's path.

    The stem is the payload's ``name``; the layer is *layer* when it is named,
    else the one that declares the payload's ``kind``. Missing directories are
    created, and the document is dumped in the payload's own key order.
    """
    if layer is None:
        path = model_element_path(model_root, payload["name"], kind=payload["kind"])
    else:
        path = model_element_path(model_root, payload["name"], layer=layer)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(dict(payload), sort_keys=False, allow_unicode=True), encoding="utf-8", newline="\n")
    return path


# ---------------------------------------------------------------------------
# The differ helpers shared by `test_differ.py`, `test_differ_identity.py` and
# `test_differ_coverage.py`: the dumped form the differ compares and the shape
# `schema.py` declares, one definition each so the suites cannot disagree.
# ---------------------------------------------------------------------------


def dump_element_yaml(model: BaseModel) -> Any:
    """The form the differ reports an item in -- what ``_diff_element`` compares."""
    return model.model_dump(by_alias=True)


def list_or_mapping_backed(annotation: Any) -> bool:
    """Whether one annotation really declares a ``list`` or a ``dict``.

    ``Annotated`` and an optional union are unwrapped first, because
    ``get_origin(list[X] | None)`` is ``types.UnionType``: reading that as "not a
    collection" would classify an optional collection as a scalar.
    ``test_differ_coverage._container_kind`` widens this to count a nested model as a mapping.
    """
    if hasattr(annotation, "__metadata__"):
        annotation = annotation.__origin__
    origin = get_origin(annotation)
    if origin in (list, dict):
        return True
    if origin in (Union, UnionType):
        return any(list_or_mapping_backed(member) for member in get_args(annotation) if member is not type(None))
    return False


def layer_element_classes() -> tuple[type[BaseModel], ...]:
    """The element classes of ``ModelSnapshot``'s fields, deduplicated.

    The production ``differ._model_members`` does the unwrapping, so the schema walks seeded from this
    agree with the one the differ recurses through.
    """
    hints = get_type_hints(ModelSnapshot)
    roots: list[type[BaseModel]] = []
    for layer in dataclasses.fields(ModelSnapshot):
        roots.extend(member for member in _model_members(hints[layer.name]) if member not in roots)
    return tuple(roots)


def make_empty_model_root(base: Path) -> Path:
    """Create an empty-but-well-formed model tree under *base* and return it.

    The degenerate input behind ``empty-4.2.2.arxml``: every layer directory
    exists and every one of them is empty.
    """
    model_root = base / "model"
    for subdir in arxml_layer_directories():
        (model_root / subdir).mkdir(parents=True, exist_ok=True)
    return model_root


def write_yaml_file(path: Path, data: dict) -> None:
    """Write one YAML element file, creating its parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, default_flow_style=False, sort_keys=False), encoding="utf-8", newline="\n")


def rewrite_element(
    model_root: Path | str, layer: str, identity: str, change: Callable[[dict[str, Any]], object], **placement: str
) -> Path:
    """Read the stored file of one element, let *change* edit its document in place, write it back; return the path.

    A test's hand-made break of a model the engine wrote: the document is the file as stored, so it holds
    only the fields the file holds. With *placement* (:func:`element_path`'s) the path is composed by the
    registry; without it the file is found by the product's own lookup, which reads the layer.
    """
    if placement:
        path = element_path(model_root, layer, identity, **placement)
    else:
        found = find_element_file(str(model_root), layer, identity)
        assert found is not None, f"no {layer} element {identity!r} to rewrite"
        path = Path(found)
    document = load_yaml_document(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict), f"{path.name} holds no mapping"
    change(document)
    write_yaml_file(path, document)
    return path


def write_project_manifest(path: Path, data: dict | None = None) -> Path:
    """Write swcraft.yaml to *path* (directory); return path to yaml file.

    When *data* is omitted a minimal manifest with all required fields and a
    full ``outputs`` block is written, matching the defaults used by the CLI.
    """
    if data is None:
        data = {
            "name": "test-project",
            "schema_version": "1.0",
            "model_root": "model",
            "dist_root": "dist",
            "views_root": "views",
            "outputs": {
                "arxml": "dist/model.arxml",
                "needs": "dist/needs.json",
            },
        }
    path.mkdir(parents=True, exist_ok=True)
    manifest = path / "swcraft.yaml"
    manifest.write_text(yaml.safe_dump(data, default_flow_style=False, sort_keys=False), encoding="utf-8", newline="\n")
    return manifest
