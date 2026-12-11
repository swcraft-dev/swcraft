"""The read side's edge between domain code and the model's storage.

Holds :class:`ModelView`, through which every consumer that takes a :data:`ModelInput` reads the model,
and :func:`as_view`. A view reads each layer on its first access and holds it, so one view handed to
every consumer reads each layer once. Its members over the raw storage (``layer_present``, ``stored_paths``,
``storage_names``, ``declared_identity``, ``stored_path_of`` and ``stored_text``) hold nothing and are asked again
on every call.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeAlias, TypeVar

from swcraft_tools.data_description import DataDescription, is_data_description_layer, read_data_description
from swcraft_tools.model_registry import current_registry
from swcraft_tools.model_state import declared_identity, scan_layer, stored_storage_names
from swcraft_tools.reader import (
    find_element_file,
    read_compositions,
    read_connectors,
    read_hardware,
    read_interfaces,
    read_layer,
    read_mapping_sets,
    read_requirements,
    read_sequences,
    read_swc_model,
    read_tasks,
)
from swcraft_tools.schema import (
    Composition,
    Connector,
    Hardware,
    Interface,
    MappingSet,
    Requirement,
    SWComponent,
    Task,
)
from swcraft_tools.schema import Sequence as ModelSequence

_T = TypeVar("_T")


class ModelView:
    """The layers of the model under one root, each read on first use and held for the view's life.

    Each accessor returns a new list over the held elements, so a caller may sort or extend it;
    the elements themselves are shared and must not be mutated.

    A read that raises is not held: the next access raises again. A missing root raises
    :class:`~swcraft_tools.model_state.ModelRootNotFoundError` on the first :attr:`swcs` access,
    a malformed file the reader's own error on the first access to its layer.

    Args:
        model_root: The model's root directory, as a string or a path.
    """

    def __init__(self, model_root: str | os.PathLike[str]) -> None:
        self._model_root = os.fspath(model_root)
        self._layers: dict[str, list[Any]] = {}
        self._data_description: DataDescription | None = None

    def _layer(self, layer: str, read: Callable[[], list[_T]]) -> list[_T]:
        """The held elements of *layer* in a new list, reading them with *read* on the first call."""
        if layer not in self._layers:
            self._layers[layer] = read()
        return list(self._layers[layer])

    @property
    def model_root(self) -> str:
        """The root this view reads, as it was given (``os.fspath`` of it); no message may name it."""
        return self._model_root

    @property
    def swcs(self) -> list[SWComponent]:
        """The ``swc`` layer's components."""
        return self._layer("swc", lambda: read_swc_model(self._model_root))

    @property
    def interfaces(self) -> list[Interface]:
        """The ``interfaces`` layer's elements."""
        return self._layer("interfaces", lambda: read_interfaces(self._model_root))

    @property
    def requirements(self) -> list[Requirement]:
        """The ``requirements`` layer's elements."""
        return self._layer("requirements", lambda: read_requirements(self._model_root))

    @property
    def compositions(self) -> list[Composition]:
        """The ``compositions`` layer's elements."""
        return self._layer("compositions", lambda: read_compositions(self._model_root))

    @property
    def connectors(self) -> list[Connector]:
        """The ``connectors`` layer's elements."""
        return self._layer("connectors", lambda: read_connectors(self._model_root))

    @property
    def tasks(self) -> list[Task]:
        """The ``tasks`` layer's elements."""
        return self._layer("tasks", lambda: read_tasks(self._model_root))

    @property
    def sequences(self) -> list[ModelSequence]:
        """The ``sequences`` layer's elements."""
        return self._layer("sequences", lambda: read_sequences(self._model_root))

    @property
    def hardware(self) -> list[Hardware]:
        """The ``hardware`` layer's elements."""
        return self._layer("hardware", lambda: read_hardware(self._model_root))

    @property
    def mapping_sets(self) -> list[MappingSet]:
        """The ``mapping_sets`` layer's elements."""
        return self._layer("mapping_sets", lambda: read_mapping_sets(self._model_root))

    @property
    def data_description(self) -> DataDescription:
        """The model's data description, read on the first access and the same object on every later one."""
        if self._data_description is None:
            self._data_description = read_data_description(self._model_root)
        return self._data_description

    def elements(self, layer: str) -> list[Any]:
        """The elements of any *layer*, by the contract's name for it, read on first use and held.

        The generic accessor beside the named ones, for a consumer that resolves its layers from the contract. It
        shares the held elements with the named accessor of the same layer, and a data description layer's with
        :attr:`data_description`, so no layer is read twice.
        """
        if is_data_description_layer(layer):
            return list(self.data_description.layer_elements(layer))
        return self._layer(layer, lambda: read_layer(self._model_root, layer))

    def written(self, layer: str, element: Any, *, replaces: Callable[[Any], bool] | None) -> None:
        """Keep the view equal to the files after *element*, of *layer*, was written by its caller.

        A writer judging many writes on one view calls it after each. A rewritten element takes the place of the one
        held element *replaces* answers true for, which is where a new read lists it (the same file, the same
        identity). A created element (*replaces* is ``None``), or a rewrite *replaces* finds no single element for,
        drops the held layer (for a data description layer, the whole data description), so the next use reads the
        files and lists it where a read does. A layer not held is left unread.
        """
        if is_data_description_layer(layer):
            held = self._data_description
            if held is None:
                return
            matches = [] if replaces is None else [each for each in held.layer_elements(layer) if replaces(each)]
            if len(matches) == 1:
                every = [*held.data_types, *held.units, *held.compu_methods, *held.data_constraints]
                self._data_description = DataDescription([element if each is matches[0] else each for each in every])
            else:
                self._data_description = None
            return
        elements = self._layers.get(layer)
        if elements is None:
            return
        positions = [] if replaces is None else [index for index, each in enumerate(elements) if replaces(each)]
        if len(positions) == 1:
            elements[positions[0]] = element
        else:
            del self._layers[layer]

    def layer_present(self, layer: str) -> bool:
        """Whether *layer*'s directory exists under the root (asked on every call); an empty one is present."""
        return scan_layer(self._model_root, layer).present

    def stored_paths(self, layer: str) -> tuple[str, ...]:
        """Every file of *layer*, model-root-relative and POSIX-spelled, in the listing's order."""
        root = Path(self._model_root)
        return tuple(
            entry.path.relative_to(root).as_posix()
            for entry in scan_layer(root, layer, registry=current_registry()).files
        )

    def storage_names(self, layer: str) -> dict[str, list[str]]:
        """``declared identity -> its files' storage names`` for *layer*, in listing order (asked on every call)."""
        return stored_storage_names(self._model_root, layer, registry=current_registry())

    def declared_identity(self, layer: str, path: str) -> str | None:
        """The identity the file at the root-relative *path* declares under *layer*'s identity field, or ``None``."""
        return declared_identity(Path(self._model_root) / path, current_registry().layer(layer).identity_field)

    def stored_path_of(self, layer: str, identity: str) -> str | None:
        """The root-relative POSIX path of *layer*'s file declaring *identity*, or ``None`` (asked on every call).

        The raw lookup of :func:`~swcraft_tools.reader.find_element_file`: an element that does not validate is
        still found, and a file that does not parse raises as that lookup raises.
        """
        found = find_element_file(self._model_root, layer, identity)
        return None if found is None else Path(found).relative_to(Path(self._model_root)).as_posix()

    def stored_text(self, layer: str, path: str) -> str:
        """The UTF-8 text of *layer*'s file at the root-relative *path*, as one of :meth:`stored_paths`."""
        del layer  # the path alone locates the file; the layer names what the caller is reading
        return (Path(self._model_root) / path).read_text(encoding="utf-8")


#: What a function that reads the model accepts: a view, or the root a new view is built over.
ModelInput: TypeAlias = ModelView | str | os.PathLike[str]


def as_view(model: ModelInput) -> ModelView:
    """*model* itself when it is a view, otherwise a new view over the root it names."""
    return model if isinstance(model, ModelView) else ModelView(model)
