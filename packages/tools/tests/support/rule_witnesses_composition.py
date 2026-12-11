"""The witness rows of the composition, connector and traceability rules.

The prefixes ``composition``, ``connector`` and ``trace``.

Each builder breaks a copy of ``examples/basic/model`` once; a trace site reporting one layer per run takes one row
per layer, built by one builder that takes the layer as an argument.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from rule_witnesses import (
    CONSUMER,
    PROVIDER,
    REQUIREMENT,
    REQUIREMENTS,
    ROOT,
    Build,
    Document,
    Witness,
    change,
    one,
    put,
)
from swcraft_tools.model_registry import production_registry

COMPOSITIONS = "compositions"
CONNECTORS = "connectors"

TRACEABILITY = "swcraft_tools.validator.traceability"

_CONNECTOR = "connectors/Example_to_Consumer.yaml"

#: The layers a kind of which declares ``satisfies``, a relation to a requirement, in the contract's order.
SATISFYING_LAYERS = tuple(
    layer
    for layer in production_registry().layer_names
    if any(
        field.name == "satisfies" and field.relation is not None and field.relation.target_layer == REQUIREMENTS
        for kind in production_registry().layer(layer).kinds
        for field in kind.fields
    )
)


def _layer_of(relative: str) -> str:
    """Return the layer whose storage directory holds the model-root-relative file *relative*."""
    registry = production_registry()
    return next(
        layer for layer in registry.layer_names if relative.startswith(f"{registry.layer(layer).storage.directory}/")
    )


#: The element of each satisfying layer a ``satisfies`` link is written on, keyed by the layer that stores it.
_LINK_HOLDERS = {
    _layer_of(relative): relative
    for relative in (PROVIDER, "interfaces/IExample.yaml", ROOT, "tasks/Task_10ms.yaml", "hardware/CORE0.yaml")
}
if set(_LINK_HOLDERS) != set(SATISFYING_LAYERS):
    raise RuntimeError(f"the link holders cover {sorted(_LINK_HOLDERS)}, the satisfying layers are {SATISFYING_LAYERS}")

#: With ``requirements``, the layers a link is read at.
LINK_LAYERS = (*SATISFYING_LAYERS, REQUIREMENTS)


def _one_composition(build: Build) -> tuple[Witness, ...]:
    return one(build, COMPOSITIONS)


def _root(mutate: Callable[[Document], object]) -> Build:
    return lambda root: change(root, ROOT, mutate)


def _connector(mutate: Callable[[Document], object]) -> Build:
    return lambda root: change(root, _CONNECTOR, mutate)


def _composition(model_root: Path, name: str, **fields: Any) -> None:
    put(model_root, f"compositions/{name}.yaml", {"name": name, "title": "Probe", **fields})


def _delegate(*delegations: Document, port: Document | None = None) -> Build:
    """``Root`` gains a boundary port (``pRoot``, provide, ``IExample`` by default) and *delegations*."""
    boundary = port or {"name": "pRoot", "direction": "provide", "interface": "IExample"}
    return _root(lambda d: d.update(ports=[boundary], delegations=list(delegations)))


def _delegation(name: str = "dOut", **fields: str) -> Document:
    return {"name": name, "port": "pRoot", "member": "ExampleSWC", "member_port": "pOut", **fields}


def _composition_rows() -> dict[str, tuple[Witness, ...]]:
    def duplicate_name(root: Path) -> None:
        _composition(root, "Sub")
        put(root, "compositions/Sub_again.yaml", {"name": "Sub", "title": "Probe"})

    def cycle(root: Path) -> None:
        _composition(root, "LoopA", members=[{"name": "b", "composition": "LoopB"}])
        _composition(root, "LoopB", members=[{"name": "a", "composition": "LoopA"}])

    def endpoint_not_a_member(root: Path) -> None:
        _composition(root, "Sub")
        change(root, _CONNECTOR, lambda d: d.update(composition="Sub"))

    port = {"name": "pRoot", "direction": "provide", "interface": "IExample"}
    return {
        "composition.duplicate-name": _one_composition(duplicate_name),
        "composition.no-root": _one_composition(_root(lambda d: d.update(root=False))),
        "composition.multiple-roots": _one_composition(lambda root: _composition(root, "Other", root=True)),
        "composition.duplicate-port": _one_composition(_root(lambda d: d.update(ports=[port, port]))),
        "composition.duplicate-member": _one_composition(
            _root(lambda d: d["members"].append({"name": "ExampleSWC", "type": "ExampleConsumerSWC"}))
        ),
        "composition.duplicate-delegation": _one_composition(
            _delegate(_delegation(), _delegation(member_port="pNope"))
        ),
        "composition.duplicate-delegation-link": _one_composition(_delegate(_delegation(), _delegation("dAgain"))),
        "composition.member-unknown-type": _one_composition(
            _root(lambda d: d["members"].append({"name": "X", "type": "Nope"}))
        ),
        "composition.member-unknown-composition": _one_composition(
            _root(lambda d: d["members"].append({"name": "X", "composition": "Nope"}))
        ),
        "composition.member-type-repeated": _one_composition(
            _root(lambda d: d["members"].append({"name": "Again", "type": "ExampleSWC"}))
        ),
        "composition.delegation-unknown-port": (
            Witness.of(_delegate(_delegation(port="pNope")), COMPOSITIONS),
            Witness.of(_delegate(_delegation(member_port="pNope")), COMPOSITIONS),
        ),
        "composition.delegation-unknown-member": _one_composition(_delegate(_delegation(member="Nope"))),
        "composition.delegation-port-direction-mismatch": _one_composition(
            _delegate(_delegation(), port={**port, "direction": "require"})
        ),
        "composition.delegation-interface-mismatch": _one_composition(
            _delegate(_delegation(), port={**port, "interface": "IDiagnosticService"})
        ),
        "composition.cycle": _one_composition(cycle),
        "composition.connector-endpoint-not-a-member": one(endpoint_not_a_member, CONNECTORS),
        "composition.delegation-connector-name-collision": _one_composition(
            _delegate(_delegation("Example_to_Consumer"))
        ),
        "composition.port-undeclared-interface": _one_composition(
            _root(lambda d: d.update(ports=[{**port, "interface": "Nope"}]))
        ),
        "composition.port-service-interface": one(
            lambda root: (
                change(root, "interfaces/IExample.yaml", lambda d: d.update(is_service=True)),
                change(root, ROOT, lambda d: d.update(ports=[port])),
            )[-1],
            COMPOSITIONS,
            "interfaces",
        ),
    }


def _connector_rows() -> dict[str, tuple[Witness, ...]]:
    def again(root: Path, document: Document, **fields: Any) -> None:
        put(root, f"connectors/{fields.get('name', 'Again')}.yaml", {**document, **fields})

    def pointer(root: Path) -> None:
        put(
            root,
            "data_types/implementation/ProbePtr.yaml",
            {"name": "ProbePtr", "kind": "pointer", "target": "uint8"},
        )
        change(root, "interfaces/IExample.yaml", lambda d: d["data_elements"][0].update(implementation_type="ProbePtr"))

    return {
        "connector.unknown-composition": one(_connector(lambda d: d.update(composition="Nope")), CONNECTORS),
        "connector.duplicate-name": one(lambda root: change(root, _CONNECTOR, lambda d: again(root, d)), CONNECTORS),
        "connector.duplicate-link": one(
            lambda root: change(root, _CONNECTOR, lambda d: again(root, d, name="Second")), CONNECTORS
        ),
        "connector.endpoint-unknown-swc": one(_connector(lambda d: d["to"].update(swc="Nope")), CONNECTORS),
        "connector.endpoint-unknown-composition": one(
            _connector(lambda d: d.update(to={"composition": "Nope", "port": "rIn"})), CONNECTORS
        ),
        "connector.endpoint-unknown-port": one(_connector(lambda d: d["to"].update(port="nope")), CONNECTORS),
        "connector.from-not-provide": one(
            _connector(lambda d: d.update(**{"from": {"swc": "ExampleConsumerSWC", "port": "rIn"}})), CONNECTORS
        ),
        "connector.to-not-require": one(
            _connector(lambda d: d.update(to={"swc": "ExampleSWC", "port": "pOut"})), CONNECTORS
        ),
        "connector.interface-mismatch": one(
            lambda root: change(root, CONSUMER, lambda d: d["ports"][0].update(interface="IDiagnosticService")),
            CONNECTORS,
        ),
        "connector.pointer-between-application-components": one(pointer, CONNECTORS),
    }


# --- the traceability rows ---


def _requirement(requirement_id: str, **fields: Any) -> Document:
    """An architecture requirement no element satisfies."""
    return {
        "id": requirement_id,
        "title": "Probe",
        "description": "A requirement a witness writes.",
        "version": 1,
        "source": "architecture",
        **fields,
    }


def _linked(layer: str, *members: str) -> Build:
    """The element of *layer* links *members*: a ``satisfies`` list, or a new requirement's ``derived_from``."""

    def build(root: Path) -> None:
        if layer == REQUIREMENTS:
            put(root, "requirements/REQ_PROBE.yaml", _requirement("REQ_PROBE", derived_from=list(members)))
        else:
            change(root, _LINK_HOLDERS[layer], lambda d: d.update(satisfies=[*d.get("satisfies", []), *members]))

    return build


def _with(requirement: Document, build: Build) -> Build:
    """*build* beside a declared *requirement*."""

    def both(root: Path) -> None:
        put(root, f"requirements/{requirement['id']}.yaml", requirement)
        build(root)

    return both


def _per_link_layer(build: Callable[[str], Build], layers: tuple[str, ...] = LINK_LAYERS) -> tuple[Witness, ...]:
    return tuple(Witness.of(build(layer), layer) for layer in layers)


def _trace_rows() -> dict[str, tuple[Witness, ...]]:
    stale = _requirement("REQ_STALE", version=2)
    dotted = _requirement("SYS.REQ.12")
    return {
        "trace.requirement-unallocated": one(
            lambda root: put(root, "requirements/REQ_PROBE.yaml", _requirement("REQ_PROBE")), REQUIREMENTS
        ),
        "trace.requirement-stub": one(
            lambda root: put(
                root, "requirements/SG_PROBE.yaml", _requirement("SG_PROBE", source="external", stub=True)
            ),
            REQUIREMENTS,
        ),
        "trace.requirement-blank-text": one(
            lambda root: put(root, "requirements/REQ_BLANK.yaml", _requirement("REQ_BLANK", description="")),
            REQUIREMENTS,
        ),
        "trace.derived-from-unknown-target": one(
            lambda root: change(root, REQUIREMENT, lambda d: d.update(derived_from=["NOPE@1"])), REQUIREMENTS
        ),
        "trace.derived-from-cycle": one(
            lambda root: change(root, REQUIREMENT, lambda d: d.update(derived_from=["REQ_EXAMPLE_001@1"])),
            REQUIREMENTS,
        ),
        "trace.decomposition-context-mismatch": one(
            lambda root: (
                put(root, "requirements/REQ_PARENT.yaml", _requirement("REQ_PARENT", asil="C")),
                put(
                    root,
                    "requirements/REQ_CHILD.yaml",
                    _requirement("REQ_CHILD", asil="B(D)", derived_from=["REQ_PARENT@1"]),
                ),
            )[-1],
            REQUIREMENTS,
        ),
        "trace.link-unknown-requirement": _per_link_layer(lambda layer: _linked(layer, "NOPE@1"), SATISFYING_LAYERS),
        "trace.duplicate-link": _per_link_layer(lambda layer: _linked(layer, "REQ_EXAMPLE_001@1", "REQ_EXAMPLE_001@1")),
        "trace.link-needs-confirmation": _per_link_layer(lambda layer: _with(stale, _linked(layer, "REQ_STALE@1"))),
        "trace.link-version-not-stated": _per_link_layer(lambda layer: _with(stale, _linked(layer, "REQ_STALE"))),
        "trace.link-unpublishable-id": _per_link_layer(lambda layer: _with(dotted, _linked(layer, "SYS.REQ.12@1"))),
    }


#: ``rule -> its rows``.
COMPOSITION_WITNESSES: dict[str, tuple[Witness, ...]] = {**_composition_rows(), **_connector_rows(), **_trace_rows()}
