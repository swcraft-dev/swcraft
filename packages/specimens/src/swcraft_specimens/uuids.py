"""The UUIDs the generator writes: one per carrier, a hash of the model's seed and the carrier's address.

A *carrier* is a kind the generator emits whose SWCraft model-contract kind declares a ``uuid`` field. Each value is
``carrier_uuid(project.uuid_seed, address)``: the first 16 bytes of a SHA-256 over the seed and the address, as a
canonical RFC 4122 version 4 string, the form SWCraft's own minter returns. The value is a hash, never a draw from the
model's random stream, so adding the UUIDs moved no other byte of a generated model; and it is keyed by the carrier's
address, never a counter, so under one seed a carrier added elsewhere renumbers nothing. What this does not reach: a
``specimen`` run's seed is the digest of its whole UUID-less model (:func:`specimen_uuid_seed`), so any change to that
model, one base type added, changes every UUID of the specimen, its unchanged addresses included.

The address is the carrier's place in the model: the contract layer name, the element's identity, then per level the
member collection key as written in the YAML and the member's identity, its ``name`` or, for an unnamed member (an
event, an access, a task's entry), its index in its list as a decimal string.

The generator never imports SWCraft, so :data:`CONTRACT_KINDS` and :data:`CARRIERS` are hand tables. A
generator test reads SWCraft's model-contract file as data and holds them to it both ways.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping

#: Every kind of ``contract.SCHEMAS`` and the SWCraft model-contract kind (``<layer>.<kind>``) it is; ``None`` for a
#: generator-only shape that is no contract kind. The keys equal ``SCHEMAS``' keys exactly (a generator test holds
#: them), so a schema kind cannot be left out.
CONTRACT_KINDS: Mapping[str, str | None] = {
    # The manifest and its outputs block are the project file, not a model layer's element.
    "manifest": None,
    "manifest.outputs": None,
    "requirements.requirement": "requirements.requirement",
    "compositions.composition": "compositions.composition",
    "compositions.port": "compositions.composition_port",
    "compositions.member": "compositions.composition_member",
    "compositions.delegation": "compositions.delegation",
    "swc.swc": "swc.swc",
    "swc.port": "swc.port",
    "swc.runnable": "swc.runnable",
    "swc.timing_event": "swc.timing_event",
    "swc.data_read": "swc.data_read",
    "swc.data_write": "swc.data_write",
    "swc.operation_call": "swc.operation_call",
    "interfaces.sender_receiver": "interfaces.sender_receiver",
    "interfaces.client_server": "interfaces.client_server",
    "interfaces.external_interface": "interfaces.external_interface",
    "interfaces.data_element": "interfaces.data_element",
    "interfaces.operation": "interfaces.operation",
    "interfaces.argument": "interfaces.argument",
    "data_types.base_type": "base_types.base_type",
    "data_types.value_type": "implementation_types.value_type",
    "data_types.implementation_array": "implementation_types.implementation_array",
    "data_types.implementation_record": "implementation_types.implementation_record",
    "data_types.implementation_element": "implementation_types.implementation_element",
    "data_types.application_type": "application_types.application_type",
    "data_types.unit": "units.unit",
    "data_types.linear": "compu_methods.linear",
    "data_types.texttable": "compu_methods.texttable",
    "data_types.table_entry": "compu_methods.table_entry",
    "data_types.data_constr": "data_constraints.data_constr",
    "data_types.mapping_set": "mapping_sets.mapping_set",
    "data_types.map": "mapping_sets.map",
    "connectors.connector": "connectors.connector",
    "connectors.endpoint": "connectors.connector_endpoint",
    "tasks.task": "tasks.task",
    "tasks.runnable_reference": "tasks.task_runnable_ref",
    "sequences.sequence": "sequences.sequence",
    "sequences.step": "sequences.sequence_step",
    "hardware.processor": "hardware.processor",
    "hardware.core": "hardware.core",
    "hardware.memory": "hardware.memory",
    "hardware.partition": "hardware.partition",
}

#: The carrier kinds: each ``contract.SCHEMAS`` kind whose contract kind declares ``field:<layer>.<kind>.uuid``. The
#: generator's contract admits and requires ``uuid`` on exactly these kinds and refuses it on every other one.
CARRIERS: frozenset[str] = frozenset(
    (
        "compositions.composition",
        "compositions.port",
        "compositions.member",
        "compositions.delegation",
        "swc.swc",
        "swc.port",
        "swc.runnable",
        "swc.timing_event",
        "swc.data_read",
        "swc.data_write",
        "swc.operation_call",
        "interfaces.sender_receiver",
        "interfaces.client_server",
        "interfaces.data_element",
        "interfaces.operation",
        "interfaces.argument",
        "data_types.base_type",
        "data_types.value_type",
        "data_types.implementation_array",
        "data_types.implementation_record",
        "data_types.implementation_element",
        "data_types.application_type",
        "data_types.unit",
        "data_types.linear",
        "data_types.texttable",
        "data_types.data_constr",
        "data_types.mapping_set",
        "connectors.connector",
        "tasks.task",
        "tasks.runnable_reference",
    )
)


def carrier_uuid(seed: bytes, address: tuple[str, ...]) -> str:
    """Return the UUID of the carrier at *address* in the model seeded by *seed*.

    ``str(uuid.UUID(bytes=SHA-256(seed + b"\\0" + "\\0".join(address))[:16], version=4))``: lowercase, hyphenated,
    version 4, RFC 4122 variant. What this does not reach: that two addresses of one model differ is the caller's
    (identities are unique per collection and the layer comes first); that no two models share a value is only as
    strong as their seeds differing.
    """
    digest = hashlib.sha256(seed + b"\0" + "\0".join(address).encode("utf-8")).digest()
    return str(uuid.UUID(bytes=digest[:16], version=4))


def preset_uuid_seed(name: str, seed: int) -> bytes:
    """Return the UUID seed of a ``generate`` run: the preset's name and its numeric seed.

    The name keeps apart presets that share one numeric seed. What this does not reach: two presets with one name and
    one seed get one seed, and so the same value at every shared address.
    """
    return b"preset\0" + name.encode("utf-8") + b"\0" + str(seed).encode("utf-8")


def specimen_uuid_seed(model_sha256: str) -> bytes:
    """Return the UUID seed of a ``specimen`` run: the digest of its model files emitted without UUIDs.

    A specimen has no numeric seed, and its preset is no stable key: a preset stating some leaves and the full passport
    it builds to give one model. The model's own digest is the seed, so both give the same values. What this does not
    reach: two specimens with one model get one seed, and so the same values.
    """
    return b"specimen\0" + model_sha256.encode("utf-8")
