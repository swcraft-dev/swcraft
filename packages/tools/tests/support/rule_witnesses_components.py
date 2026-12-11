"""The witness rows of the component rules.

The prefixes ``swc``, ``port``, ``name``, ``identifier``, ``text``, ``storage`` and ``model``.

Each builder breaks a copy of ``examples/basic/model`` once; a site reporting one layer per run takes one row per
layer, built by one builder that takes the layer as an argument. The two storage rules cannot be written on every
host (a case-only pair, a device name), so their rows add an alias to the view's listing instead (:func:`_aliased`).
``model.unknown-key`` takes one row per layer its ``appliesTo`` names.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest import mock

from model_contract_fixtures import load_contract, unknown_key_applies_to
from model_files import model_element_storage_name
from rule_witnesses import (
    APP,
    CONSUMER,
    IMPL,
    INTERFACES,
    PROVIDER,
    REQUIREMENT,
    SR_INTERFACE,
    SWC,
    Build,
    Document,
    Witness,
    change,
    one,
    put,
)
from swcraft_tools import model_view
from swcraft_tools.model_registry import production_registry
from swcraft_tools.model_state import LayerFile, LayerScan

EVENTS = "swcraft_tools.validator.events"

_CS_INTERFACE = "interfaces/IDiagnosticService.yaml"

#: Every declared layer, in the contract's order.
LAYERS = production_registry().layer_names

#: The layers whose element names are ARXML ``SHORT-NAME``s: the identifier and name-space rules read these.
NAMED_LAYERS = tuple(layer for layer in LAYERS if production_registry().layer(layer).arxml_bound)


def _payloads(name: str) -> dict[str, Document]:
    """Return a conforming document named *name* for each probe kind, keyed by the kind."""
    return {
        "swc": {"name": name, "type": "application", "handle_termination_and_restart": "no_support"},
        "sender_receiver": {
            "name": name,
            "kind": "sender_receiver",
            "data_elements": [{"name": "v", "implementation_type": "uint8"}],
        },
        "connector": {
            "name": name,
            "from": {"swc": "ExampleSWC", "port": "pOut"},
            "to": {"swc": "ExampleConsumerSWC", "port": "rIn"},
        },
        "enum": {"name": name, "kind": "enum", "literals": [{"name": "P", "value": 0}]},
        "value_type": {"name": name, "kind": "value_type", "base": "uint8_base"},
        "base_type": {
            "name": name,
            "kind": "base_type",
            "size": 8,
            "encoding": "NONE",
            "native_declaration": "uint8_t",
        },
        "requirement": {
            "id": name,
            "title": "Probe",
            "description": "A probe.",
            "version": 1,
            "source": "architecture",
        },
        "composition": {"name": name, "title": "Probe"},
        "task": {"name": name, "period": 0.01, "priority": 3, "partition": "PARTITION0"},
        "sequence": {
            "name": name,
            "task": "Task_10ms",
            "title": "Probe",
            "steps": [{"swc": "ExampleConsumerSWC", "runnable": "ExampleConsumerRun"}],
        },
        "partition": {"name": name, "kind": "partition", "core": "CORE0"},
        "mapping_set": {"name": name, "maps": []},
        "unit": {"name": name},
        "texttable": {"name": name, "kind": "texttable", "entries": [{"name": "PARK", "value": 0}]},
        "data_constr": {"name": name, "min": 0},
    }


def _fresh(layer: str, name: str) -> Document:
    """Return a new element of *layer* named *name* that breaks no rule of its own."""
    payloads = _payloads(name)
    (kind,) = (kind.kind for kind in production_registry().layer(layer).top_level_kinds if kind.kind in payloads)
    return payloads[kind]


def _path(layer: str, stem: str) -> str:
    """The model-root-relative file of *stem* in *layer*; a component goes into the ``example`` group."""
    if layer == SWC:
        return f"swc/example/{stem}.yaml"
    return model_element_storage_name(stem, layer=layer)


def _add(root: Path, layer: str, name: str, *, stem: str | None = None, **fields: Any) -> str:
    """Write a fresh element of *layer* named *name*, with *fields* added, and return its file."""
    relative = _path(layer, stem or name)
    put(root, relative, {**_fresh(layer, name), **fields})
    return relative


def _adding(layer: str, name: str, *, stem: str | None = None, **fields: Any) -> Build:
    """Return the build that writes one fresh element, as :func:`_add` does."""

    def build(root: Path) -> None:
        _add(root, layer, name, stem=stem, **fields)

    return build


# --- the per-layer rows ---


def _declared(layer: str) -> Build:
    """An element of *layer* whose declared name is no Identifier."""
    return _adding(layer, "Probe Bad", stem="ProbeBad")


def _case_pair(layer: str) -> Build:
    """Two elements of *layer* whose names differ only in case, in two files."""

    def build(root: Path) -> None:
        _add(root, layer, "ProbeCase")
        _add(root, layer, "PROBECASE", stem="ProbeCase_again")

    return build


def _described(layer: str) -> Build:
    """An element of *layer* whose description holds a character XML 1.0 cannot carry."""
    return _adding(layer, _NAME[layer], description="bell\x07")


#: The layers a kind of which declares ``uuid``: the identity rule and the text rule's ``uuid`` arm read these.
UUID_LAYERS = production_registry().layers_declaring("uuid")

_UUID = "00000000-0000-4000-8000-000000000001"


def _bad_uuid(layer: str) -> Build:
    """An element of *layer* whose ``uuid`` holds a character XML 1.0 cannot carry."""
    return _adding(layer, _NAME[layer], uuid="bell\x07")


def _duplicate_uuid(layer: str) -> Build:
    """An element of *layer* holding the UUID the provider component holds too."""

    def build(root: Path) -> None:
        _add(root, layer, _NAME[layer], uuid=_UUID)
        change(root, PROVIDER, lambda document: document.update(uuid=_UUID))

    return build


def _missing_uuid(layer: str) -> Build:
    """An element of *layer* written without its ``uuid``, as a file written before the field existed."""
    return _adding(layer, _NAME[layer])


def _unknown_key(layer: str) -> Build:
    """An element of *layer* carrying a key its kind does not declare."""
    return _adding(layer, _NAME[layer], probe_unknown_key=1)


def _stored(layer: str) -> Build:
    """A conforming element of *layer*, the file the storage rows alias."""
    return _adding(layer, _NAME[layer])


#: The name of the probe element of each layer: a requirement id may not hold what a name may.
_NAME = {layer: "PROBE_REQ_001" if layer == "requirements" else "ProbeStored" for layer in LAYERS}


@contextmanager
def _aliased(relative: str, alias: str) -> Iterator[None]:
    """List the file *relative* a second time as *alias*, a file name in its directory, for the view.

    The view's listing (``model_view.scan_layer``), its identity read (``model_view.declared_identity``) and its
    text read (``ModelView.stored_text``) answer the alias as the real file, on every host; the readers that load
    the model are not touched, so the alias is no element of its own. Raise when a patch never answered the alias.
    """
    real_scan = model_view.scan_layer
    real_identity = model_view.declared_identity
    real_text = model_view.ModelView.stored_text
    directory, _, _ = relative.rpartition("/")
    aliased = f"{directory}/{alias}"
    reached: dict[str, int] = {"scan_layer": 0, "declared_identity": 0, "stored_text": 0}

    def scan(root: Path | str, layer: str, **kwargs: Any) -> LayerScan:
        listing = real_scan(root, layer, **kwargs)
        extra = tuple(
            LayerFile(path=Path(root) / aliased, placement=entry.placement)
            for entry in listing.files
            if entry.path.relative_to(Path(root)).as_posix() == relative
        )
        reached["scan_layer"] += len(extra)
        return LayerScan(present=listing.present, files=listing.files + extra)

    def identity(path: Path, identity_field: str) -> str | None:
        if path.as_posix().endswith(f"/{aliased}"):
            reached["declared_identity"] += 1
            path = path.with_name(relative.rpartition("/")[2])
        return real_identity(path, identity_field)

    def text(view: model_view.ModelView, layer: str, path: str) -> str:
        reached["stored_text"] += path == aliased
        return real_text(view, layer, relative if path == aliased else path)

    with (
        mock.patch.object(model_view, "scan_layer", scan),
        mock.patch.object(model_view, "declared_identity", identity),
        mock.patch.object(model_view.ModelView, "stored_text", text),
    ):
        yield
    unreached = sorted(name for name, calls in reached.items() if not calls)
    if unreached:
        raise AssertionError(f"the alias of {relative} was answered by no call of {unreached}")


def _unknown_key_rows() -> tuple[Witness, ...]:
    """Return one row per layer ``model.unknown-key``'s ``appliesTo`` names, in the contract's order."""
    applies = set(unknown_key_applies_to(load_contract()))
    return tuple(Witness.of(_unknown_key(layer), layer) for layer in LAYERS if layer in applies)


def _swap_stem_case(name: str) -> str:
    """Swap the case of ``name``'s stem and keep its ``.yaml`` suffix, which the listing's suffix filter reads."""
    stem, dot, suffix = name.rpartition(".")
    return f"{stem.swapcase()}{dot}{suffix}"


def _storage_rows(alias: Callable[[str], str]) -> tuple[Witness, ...]:
    """One row per layer: the layer's probe file listed again as ``alias(its file name)``."""
    rows = []
    for layer in LAYERS:
        relative = _path(layer, _NAME[layer])
        rows.append(
            Witness(
                build=_stored(layer),
                layers=frozenset({layer}),
                context=functools.partial(_aliased, relative, alias(relative.rpartition("/")[2])),
            )
        )
    return tuple(rows)


# --- the identifier forms ---


def _long_enum(root: Path) -> None:
    """An enum whose conforming name the ``_CompuMethod`` form lengthens past 128 characters."""
    put(root, _path(APP, "LongEnum"), {"name": "V" * 124, "kind": "enum", "literals": [{"name": "P", "value": 0}]})


def _long_bounded(root: Path) -> None:
    """A bounded value type whose ``_Range`` form exceeds 128 characters."""
    put(
        root,
        _path(IMPL, "LongBounded"),
        {"name": "V" * 124, "kind": "value_type", "base": "float32_base", "value_min": 0, "value_max": 9},
    )


def _long_component(root: Path) -> None:
    """A component whose ``_Implementation`` form exceeds 128 characters."""
    put(root, _path(SWC, "LongSwc"), _fresh(SWC, "V" * 120))


def _long_init_constant(root: Path) -> None:
    """An interface and element whose joint ``{interface}_{element}_Init`` exceeds the budget."""
    put(
        root,
        _path(INTERFACES, "LongInit"),
        {**_fresh(INTERFACES, "I" * 70), "data_elements": [{"name": "e" * 60, "implementation_type": "uint8"}]},
    )


def _long_access_point(root: Path) -> None:
    """A read through a port and of an element whose joint ``R_{port}_{element}`` exceeds the budget."""
    element = "e" * 60
    put(
        root,
        _path(INTERFACES, "IProbe"),
        {**_fresh(INTERFACES, "IProbe"), "data_elements": [{"name": element, "implementation_type": "uint8"}]},
    )

    def mutate(document: Document) -> None:
        document["ports"].append({"name": "r" * 70, "direction": "require", "interface": "IProbe"})
        document["runnables"][0]["reads"] = [{"port": "r" * 70, "element": element}]

    change(root, CONSUMER, mutate)


# --- the component builders, from the message gate's corpus ---


def _operation_event(port: str, operation: str = "ReadDtc") -> dict[str, str]:
    return {"type": "operation", "port": port, "operation": operation}


def _data_event(port: str, element: str = "value") -> dict[str, str]:
    return {"type": "data", "port": port, "element": element}


def _returned_diag() -> dict[str, str]:
    return {"type": "call_returned", "port": "rDiag", "operation": "ReadDtc"}


def _serve(root: Path, events: list[dict[str, str]], provide_diagnostics: bool = False) -> None:
    """``ExampleSWC`` gains a runnable ``Serve`` started by *events*, and a ``pDiag`` provide port when asked."""

    def mutate(document: Document) -> None:
        if provide_diagnostics:
            document["ports"].append({"name": "pDiag", "direction": "provide", "interface": "IDiagnosticService"})
        document["runnables"].append({"name": "Serve", "events": events})

    change(root, PROVIDER, mutate)


def _async_calls(root: Path, *runnables: tuple[list[dict[str, Any]], list[dict[str, Any]]]) -> None:
    """The consumer gains a ``rDiag`` client port and one runnable ``AsyncN`` per ``(events, calls)``."""

    def mutate(document: Document) -> None:
        document["ports"].append({"name": "rDiag", "direction": "require", "interface": "IDiagnosticService"})
        for index, (events, calls) in enumerate(runnables):
            document["runnables"].append(
                {
                    "name": f"Async{index}",
                    "events": events or [{"type": "timing", "period": 0.1}],
                    "calls": [{"port": "rDiag", "operation": "ReadDtc", **call} for call in calls],
                }
            )

    change(root, CONSUMER, mutate)


def _queue(root: Path, queue_length: int | None = None) -> None:
    """``IExample.value`` queued; with *queue_length*, the consumer's ``rIn`` gives it one."""
    change(root, SR_INTERFACE, lambda d: d["data_elements"][0].update(sw_impl_policy="queued"))
    if queue_length is not None:
        change(
            root,
            CONSUMER,
            lambda d: d["ports"][0].update(com_specs=[{"data_element": "value", "queue_length": queue_length}]),
        )


def _interface_stub(root: Path, dest: str, **fields: Any) -> None:
    put(
        root,
        "interfaces/IForeign.yaml",
        {
            "name": "IForeign",
            "kind": "external_interface",
            "external_ref": "/Foreign/PortInterfaces/IForeign",
            "external_dest": dest,
            **fields,
        },
    )


def _consumer_event_on_a_stub(root: Path, dest: str) -> None:
    """A require port on an interface stub of *dest*, and one data-received event through it."""
    _interface_stub(root, dest)

    def mutate(document: Document) -> None:
        document["ports"].append({"name": "rForeign", "direction": "require", "interface": "IForeign"})
        document["runnables"][0]["events"].append(_data_event("rForeign"))

    change(root, CONSUMER, mutate)


def _component_stub(root: Path, ref: str, dest: str) -> None:
    put(
        root,
        "swc/example/Stub.yaml",
        {"name": "Stub", "type": "application", "external": True, "external_ref": ref, "external_dest": dest},
    )


def _provider(mutate: Callable[[Document], object]) -> Build:
    return lambda root: change(root, PROVIDER, mutate)


def _consumer(mutate: Callable[[Document], object]) -> Build:
    return lambda root: change(root, CONSUMER, mutate)


def _one_swc(build: Build) -> tuple[Witness, ...]:
    return one(build, SWC)


def _per_layer(build: Callable[[str], Build], layers: tuple[str, ...]) -> tuple[Witness, ...]:
    return tuple(Witness.of(build(layer), layer) for layer in layers)


_STUB_REF = "/Foreign/Pkg/ComponentTypes/Stub"
_STUB_DEST = "APPLICATION-SW-COMPONENT-TYPE"
_WCET = {"wcet": "1us", "wcet_type": "gross"}


def _access_rows() -> dict[str, tuple[Witness, ...]]:
    return {
        "swc.access.direction-mismatch": _one_swc(
            _provider(lambda d: d["runnables"][0].update(reads=[{"port": "pOut", "element": "value"}]))
        ),
        "swc.access.interface-kind-mismatch": _one_swc(
            _consumer(lambda d: d["runnables"][0].update(calls=[{"port": "rIn", "operation": "ReadDtc"}]))
        ),
        "swc.access.unknown-element": _one_swc(
            _consumer(lambda d: d["runnables"][0].update(reads=[{"port": "rIn", "element": "nope"}]))
        ),
        "swc.access.unknown-operation": _one_swc(
            _consumer(
                lambda d: (
                    d["ports"].append({"name": "rDiag", "direction": "require", "interface": "IDiagnosticService"}),
                    d["runnables"][0].update(calls=[{"port": "rDiag", "operation": "Nope"}]),
                )
            )
        ),
        "swc.access.unknown-port": _one_swc(
            _consumer(lambda d: d["runnables"][0].update(reads=[{"port": "nope", "element": "value"}]))
        ),
        # `R_{port}_{element}`: port `r_x` reading `c` and port `r` reading `x_c` both derive `R_r_x_c`.
        "swc.access.name-collision": _one_swc(
            lambda root: (
                change(
                    root,
                    SR_INTERFACE,
                    lambda d: d["data_elements"].extend(
                        [
                            {"name": "c", "implementation_type": "float32"},
                            {"name": "x_c", "implementation_type": "float32"},
                        ]
                    ),
                ),
                change(
                    root,
                    CONSUMER,
                    lambda d: (
                        d["ports"].extend(
                            [
                                {"name": "r_x", "direction": "require", "interface": "IExample"},
                                {"name": "r", "direction": "require", "interface": "IExample"},
                            ]
                        ),
                        d["runnables"][0].update(
                            reads=[{"port": "r_x", "element": "c"}, {"port": "r", "element": "x_c"}]
                        ),
                    ),
                ),
            )[-1]
        ),
        "swc.access.queued-read-by-value": one(
            lambda root: (
                _queue(root, queue_length=1),
                change(
                    root,
                    CONSUMER,
                    lambda d: d["runnables"][0].update(reads=[{"port": "rIn", "element": "value", "by": "value"}]),
                ),
            )[-1],
            INTERFACES,
            SWC,
        ),
        "swc.access.queued-implicit-read": one(
            lambda root: (
                change(root, SR_INTERFACE, lambda d: d["data_elements"][0].update(sw_impl_policy="queued")),
                change(
                    root,
                    CONSUMER,
                    lambda d: (
                        d["ports"][0].update(com_specs=[{"data_element": "value", "queue_length": 4}]),
                        d["runnables"][0].update(reads=[{"port": "rIn", "element": "value", "by": "implicit"}]),
                    ),
                ),
            )[-1],
            INTERFACES,
            SWC,
        ),
        "swc.access.implicit-read-enable-update": _one_swc(
            _consumer(
                lambda d: (
                    d["ports"][0].update(com_specs=[{"data_element": "value", "enable_update": True}]),
                    d["runnables"][0].update(reads=[{"port": "rIn", "element": "value", "by": "implicit"}]),
                )
            )
        ),
    }


def _event_rows() -> dict[str, tuple[Witness, ...]]:
    return {
        "swc.operation-event.unknown-port": _one_swc(lambda root: _serve(root, [_operation_event("nope")])),
        "swc.operation-event.direction-mismatch": _one_swc(
            lambda root: (
                change(
                    root,
                    PROVIDER,
                    lambda d: d["ports"].append(
                        {"name": "rDiag", "direction": "require", "interface": "IDiagnosticService"}
                    ),
                ),
                _serve(root, [_operation_event("rDiag")]),
            )[-1]
        ),
        "swc.operation-event.interface-kind-mismatch": _one_swc(lambda root: _serve(root, [_operation_event("pOut")])),
        "swc.operation-event.unknown-operation": _one_swc(
            lambda root: _serve(root, [_operation_event("pDiag", "Nope")], True)
        ),
        "swc.operation-event.duplicate-binding": _one_swc(
            lambda root: (
                _serve(root, [_operation_event("pDiag")], True),
                change(
                    root,
                    PROVIDER,
                    lambda d: d["runnables"].append({"name": "ServeAgain", "events": [_operation_event("pDiag")]}),
                ),
            )[-1]
        ),
        "swc.operation-event.incompatible-signatures": _one_swc(
            lambda root: (
                change(
                    root,
                    _CS_INTERFACE,
                    lambda d: d["operations"].append(
                        {
                            "name": "Reset",
                            "arguments": [{"name": "mode", "direction": "in", "implementation_type": "uint8"}],
                        }
                    ),
                ),
                _serve(root, [_operation_event("pDiag"), _operation_event("pDiag", "Reset")], True),
            )[-1]
        ),
        "swc.data-event.unknown-port": _one_swc(
            _consumer(lambda d: d["runnables"][0]["events"].append(_data_event("nope")))
        ),
        "swc.data-event.direction-mismatch": _one_swc(
            _provider(lambda d: d["runnables"][0]["events"].append(_data_event("pOut")))
        ),
        "swc.data-event.interface-kind-mismatch": (
            Witness.of(
                _consumer(
                    lambda d: (
                        d["ports"].append({"name": "rDiag", "direction": "require", "interface": "IDiagnosticService"}),
                        d["runnables"][0]["events"].append(_data_event("rDiag")),
                    )
                ),
                SWC,
            ),
            Witness.of(lambda root: _consumer_event_on_a_stub(root, "MODE-SWITCH-INTERFACE"), SWC),
        ),
        "swc.data-event.unknown-element": (
            Witness.of(_consumer(lambda d: d["runnables"][0]["events"].append(_data_event("rIn", "nope"))), SWC),
            Witness.of(lambda root: _consumer_event_on_a_stub(root, "SENDER-RECEIVER-INTERFACE"), SWC),
        ),
        "swc.timing_event.disabled-mode-port": _one_swc(
            _consumer(
                lambda d: d["runnables"][0]["events"][0].update(
                    disabled_modes=[
                        {"port": "rMode", "mode_group_ref": "/Modes/IModes/Mode", "mode_ref": "/Modes/Group/Off"}
                    ]
                )
            )
        ),
        "swc.call.mixed-synchrony": _one_swc(
            lambda root: _async_calls(root, ([], [{"asynchronous": True, "poll": True}]), ([], [{}]))
        ),
        "swc.call.timeout-mismatch": _one_swc(
            lambda root: _async_calls(
                root,
                ([], [{"asynchronous": True, "poll": True, "timeout": 0.1}]),
                ([], [{"asynchronous": True, "poll": True, "timeout": 0.2}]),
            )
        ),
        "swc.call.async-without-result": _one_swc(lambda root: _async_calls(root, ([], [{"asynchronous": True}]))),
        "swc.call.several-results": _one_swc(
            lambda root: _async_calls(root, ([], [{"asynchronous": True, "poll": True}]), ([_returned_diag()], []))
        ),
        "swc.call-returned-event.unknown-call": _one_swc(lambda root: _async_calls(root, ([_returned_diag()], []))),
        "swc.call-returned-event.ambiguous-call": _one_swc(
            lambda root: _async_calls(
                root, ([], [{"asynchronous": True}]), ([], [{"asynchronous": True}]), ([_returned_diag()], [])
            )
        ),
        "swc.call.init-runnable-result": _one_swc(
            lambda root: _async_calls(root, ([{"type": "init"}], [{"asynchronous": True, "poll": True}]))
        ),
    }


def _port_rows() -> dict[str, tuple[Witness, ...]]:
    return {
        "port.undeclared-interface": _one_swc(_provider(lambda d: d["ports"][0].update(interface="Nope"))),
        "swc.port.com-spec-unknown-element": _one_swc(
            _consumer(lambda d: d["ports"][0].update(com_specs=[{"data_element": "absent"}]))
        ),
        "swc.port.com-spec-inapplicable": (
            Witness.of(
                _provider(lambda d: d["ports"][0].update(com_specs=[{"data_element": "value", "enable_update": True}])),
                INTERFACES,
                SWC,
            ),
            # A provide port on a stub listing the element states a receiver's queue length.
            Witness.of(
                lambda root: (
                    _interface_stub(root, "SENDER-RECEIVER-INTERFACE", data_elements=["x"]),
                    change(
                        root,
                        PROVIDER,
                        lambda d: d["ports"].append(
                            {
                                "name": "pStub",
                                "direction": "provide",
                                "interface": "IForeign",
                                "com_specs": [{"data_element": "x", "queue_length": 2}],
                            }
                        ),
                    ),
                )[-1],
                SWC,
            ),
        ),
        "swc.port.com-spec-on-stub": _one_swc(
            lambda root: (
                _interface_stub(root, "SENDER-RECEIVER-INTERFACE", data_elements=["x"]),
                change(
                    root,
                    CONSUMER,
                    lambda d: d["ports"].append(
                        {
                            "name": "rStub",
                            "direction": "require",
                            "interface": "IForeign",
                            "com_specs": [{"data_element": "x", "init": 0}],
                        }
                    ),
                ),
            )[-1]
        ),
        "swc.port.queued-receiver-without-queue-length": one(_queue, INTERFACES, SWC),
    }


def _behaviour_rows() -> dict[str, tuple[Witness, ...]]:
    return {
        "swc.undeclared-termination-and-restart": _one_swc(
            _provider(lambda d: d.pop("handle_termination_and_restart"))
        ),
        "swc.runnable.symbol-not-c-identifier": _one_swc(_provider(lambda d: d["runnables"][0].update(symbol="1bad"))),
        "name.duplicate-runnable-symbol": _one_swc(
            _provider(lambda d: d["runnables"].append({"name": "Second", "symbol": d["runnables"][0]["name"]}))
        ),
        "swc.variable.undeclared-type": _one_swc(
            _consumer(
                lambda d: d.update(variables=[{"name": "Shared", "access": "explicit", "implementation_type": "Nope"}])
            )
        ),
        "swc.variable.pointer-type": one(
            lambda root: (
                put(root, _path(IMPL, "ProbePtr"), {"name": "ProbePtr", "kind": "pointer", "target": "float32"}),
                change(
                    root,
                    CONSUMER,
                    lambda d: d.update(
                        variables=[{"name": "Shared", "access": "explicit", "implementation_type": "ProbePtr"}]
                    ),
                ),
            )[-1],
            IMPL,
            SWC,
        ),
        "swc.variable-access.unknown-variable": _one_swc(
            _consumer(lambda d: d["runnables"][0].update(reads_variables=[{"variable": "Nope"}]))
        ),
        "swc.variable.read-without-init": _one_swc(
            _consumer(
                lambda d: (
                    d.update(variables=[{"name": "Shared", "access": "implicit", "implementation_type": "float32"}]),
                    d["runnables"][0].update(reads_variables=[{"variable": "Shared"}]),
                )
            )
        ),
        "swc.exclusive-area.unknown-area": _one_swc(
            _consumer(lambda d: d["runnables"][0].update(runs_inside=[{"area": "Nope"}]))
        ),
        "swc.unknown-mapping-set": _one_swc(_provider(lambda d: d.update(data_type_mappings=["Nope"]))),
    }


def _stub_rows() -> dict[str, tuple[Witness, ...]]:
    return {
        "swc.external-incomplete-reference": (
            Witness.of(lambda root: _component_stub(root, _STUB_REF, " "), SWC),
            Witness.of(lambda root: _component_stub(root, "not a path at all", _STUB_DEST), SWC),
            Witness.of(lambda root: _component_stub(root, _STUB_REF, "not-a-dest"), SWC),
        ),
        "swc.external-reference-inside-generated-package": _one_swc(
            lambda root: _component_stub(root, "/ComponentTypes/ExampleSWC", _STUB_DEST)
        ),
        "swc.external-reference-without-stub": _one_swc(_provider(lambda d: d.update(external_ref=_STUB_REF))),
        "swc.external-with-ports": _one_swc(
            _provider(
                lambda d: d.update(
                    external=True, external_ref="/Foreign/Pkg/ComponentTypes/ExampleSWC", external_dest=_STUB_DEST
                )
            )
        ),
    }


def _name_rows() -> dict[str, tuple[Witness, ...]]:
    return {
        "name.duplicate-swc": _one_swc(
            lambda root: change(root, PROVIDER, lambda d: put(root, "swc/other/ExampleSWC.yaml", d))
        ),
        "name.duplicate-port": _one_swc(_provider(lambda d: d["ports"].append(dict(d["ports"][0])))),
        "name.duplicate-runnable": _one_swc(_provider(lambda d: d["runnables"].append({"name": "ExampleRun"}))),
        # `ExampleRun`'s timing event is named `TMT_ExampleRun`; the runnable below takes that SHORT-NAME.
        "name.runnable-event-collision": _one_swc(
            _provider(lambda d: d["runnables"].append({"name": "TMT_ExampleRun"}))
        ),
        "name.duplicate-event": _one_swc(
            _provider(
                lambda d: (
                    d["runnables"][0]["events"][0].update(name="Tick"),
                    d["runnables"].append({"name": "Other", "events": [{"type": "init", "name": "Tick"}]}),
                )
            )
        ),
        "name.swc-implementation-collision": _one_swc(
            lambda root: put(root, _path(SWC, "ExampleSWC_Implementation"), _fresh(SWC, "ExampleSWC_Implementation"))
        ),
        "name.swc-timing-collision": _one_swc(
            lambda root: (
                change(root, PROVIDER, lambda d: d["runnables"][0].update(_WCET)),
                put(root, _path(SWC, "ExampleSWC_Timing"), _fresh(SWC, "ExampleSWC_Timing")),
            )[-1]
        ),
        "name.duplicate-component-type": one(_adding("compositions", "ExampleSWC"), "compositions"),
        "name.composition-implementation-collision": one(
            _adding("compositions", "ExampleSWC_Implementation"), "compositions"
        ),
        "name.composition-timing-collision": one(
            lambda root: (
                change(root, PROVIDER, lambda d: d["runnables"][0].update(_WCET)),
                _add(root, "compositions", "ExampleSWC_Timing"),
            )[0],
            "compositions",
        ),
        "name.duplicate-interface": one(
            lambda root: change(root, SR_INTERFACE, lambda d: put(root, "interfaces/IExample_again.yaml", d)),
            INTERFACES,
        ),
        "name.duplicate-data-element": one(
            lambda root: change(
                root,
                SR_INTERFACE,
                lambda d: d["data_elements"].append({"name": "value", "implementation_type": "uint8"}),
            ),
            INTERFACES,
        ),
        "name.duplicate-operation": one(
            lambda root: change(root, _CS_INTERFACE, lambda d: d["operations"][1].update(name="ReadDtc")), INTERFACES
        ),
        "name.duplicate-argument": one(
            lambda root: change(
                root, _CS_INTERFACE, lambda d: d["operations"][0]["arguments"][1].update(name="dtc_id")
            ),
            INTERFACES,
        ),
        "name.duplicate-requirement": one(
            lambda root: change(root, REQUIREMENT, lambda d: put(root, "requirements/REQ_EXAMPLE_001~1.yaml", d)),
            "requirements",
        ),
        "name.name-space-collision": _per_layer(_case_pair, NAMED_LAYERS),
    }


def _rows() -> dict[str, tuple[Witness, ...]]:
    return {
        **_access_rows(),
        **_event_rows(),
        **_port_rows(),
        **_behaviour_rows(),
        **_stub_rows(),
        **_name_rows(),
        "identifier.declared": _per_layer(_declared, NAMED_LAYERS),
        "identifier.generated": (
            Witness.of(_long_enum, APP, site=(EVENTS, "_identifier_reporters._report_generated")),
            Witness.of(_long_bounded, IMPL, site=(EVENTS, "_identifier_reporters._report_generated")),
            Witness.of(_long_component, SWC, site=(EVENTS, "_identifier_reporters._report_generated")),
            Witness.of(_long_init_constant, INTERFACES, site=(EVENTS, "_identifier_reporters._report_generated")),
            Witness.of(_long_access_point, SWC, site=(EVENTS, "_identifier_reporters._report_generated")),
        ),
        "text.xml-unrepresentable-character": (
            *_per_layer(_described, tuple(layer for layer in LAYERS if layer != "sequences")),
            *_per_layer(_bad_uuid, UUID_LAYERS),
        ),
        "identity.duplicate-uuid": tuple(Witness.of(_duplicate_uuid(layer), *{layer, SWC}) for layer in UUID_LAYERS),
        "identity.missing-uuid": tuple(Witness.of(_missing_uuid(layer), layer) for layer in UUID_LAYERS),
        "model.unknown-key": _unknown_key_rows(),
        "storage.filename-case-collision": _storage_rows(_swap_stem_case),
        "storage.reserved-device-name": _storage_rows(lambda _name: "NUL.yaml"),
    }


#: ``rule -> its rows``.
COMPONENT_WITNESSES: dict[str, tuple[Witness, ...]] = _rows()
