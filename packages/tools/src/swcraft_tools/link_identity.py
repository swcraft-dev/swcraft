"""A link's identity: what a link's two ends are and how each is recognised.

The elements that can carry ``satisfies`` (:func:`linkable_targets`), the kinds a new link may name
(:data:`NEVER_LINKED_KINDS`, :data:`PROPOSED_KINDS`) and the address of a link site
(:func:`site_target`); the elements whose ``satisfies`` names each requirement (:func:`requirement_link_sites`); a
requirement's document (:func:`document_of`); the exact JSON dump and its digest (:func:`dump_json`,
:func:`canonical_digest`); and the refusal of an ambiguous identity (:data:`STOPPING_RULES`).

It imports neither ``writer``, ``editing``, ``allocation`` nor ``scipy``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from swcraft_tools.model_state import ModelState
from swcraft_tools.schema import ExternalInterface, Requirement, SWComponent
from swcraft_tools.trace import LinkedElement, LinkSite, is_element_form, link_sites_of_state, parse_link, site_kind
from swcraft_tools.trace_address import (
    SAFE_INTEGER_BITS,
    TargetAddress,
    TraceExperimentError,
    address_order_key,
    exact_decimal,
)

if TYPE_CHECKING:
    from swcraft_tools.validator import ConsistencyResult


# ---------------------------------------------------------------------------
# The targets
# ---------------------------------------------------------------------------

#: The kinds a new link never names: nothing is linked to a composition, the first level of a link is a software
#: component. A ``satisfies`` member the model holds on one stays, and every reader of the model's links reads it.
NEVER_LINKED_KINDS: Final = frozenset({"composition"})
#: The kinds the AI may propose: a software component, and a port or a runnable of one, which is a link to its
#: component too. A person may also choose an interface, a task or a hardware element.
PROPOSED_KINDS: Final = frozenset({"swc", "port", "runnable"})
#: Why an approval of an element of :data:`NEVER_LINKED_KINDS` is not written.
NEVER_LINKED: Final = "nothing is linked to a composition: link a software component, or a port or a runnable of one"


class LinkableTarget(NamedTuple):
    """One element that can carry ``satisfies``: its address and the element itself."""

    address: TargetAddress
    element: Any


def linkable_targets(state: ModelState) -> list[LinkableTarget]:
    """Return every element of *state* that can carry ``satisfies``, stubs excepted, in the address order.

    A component with its ports and runnables, an interface, a composition, a task and a hardware element of each
    kind. An external component, its ports and runnables, and an external interface are stubs and never listed.
    """
    found: list[LinkableTarget] = []
    for swc in state["swc"]:
        component: SWComponent = swc
        if component.external:
            continue
        found.append(LinkableTarget(TargetAddress("swc", None, component.name), component))
        found += [LinkableTarget(TargetAddress("port", component.name, port.name), port) for port in component.ports]
        found += [
            LinkableTarget(TargetAddress("runnable", component.name, runnable.name), runnable)
            for runnable in component.runnables
        ]
    for interface in state["interfaces"]:
        if not isinstance(interface, ExternalInterface):
            found.append(LinkableTarget(TargetAddress("interface", None, interface.name), interface))
    for layer, kind in (("compositions", "composition"), ("tasks", "task")):
        found += [LinkableTarget(TargetAddress(kind, None, element.name), element) for element in state[layer]]
    found += [LinkableTarget(TargetAddress(element.kind, None, element.name), element) for element in state["hardware"]]
    return sorted(found, key=lambda target: address_order_key(target.address))


def site_target(layer: str, element: SWComponent | LinkedElement, site: LinkSite) -> TargetAddress:
    """Return the address of what holds *site*, *element*'s ``satisfies`` member in *layer*.

    A port's or a runnable's site names its component as the owner; an element's own list names the element.
    The ``kind`` is :func:`swcraft_tools.trace.site_kind`'s.
    """
    kind = site_kind(layer, element, site)
    if site.owner is not None:
        return TargetAddress(kind, element.name, site.owner[1])
    return TargetAddress(kind, None, element.name)


def requirement_link_sites(layers: Mapping[str, Iterable[Any]]) -> dict[str, set[tuple[TargetAddress, int | None]]]:
    """Map each requirement id a ``satisfies`` member of *layers* names to the members' targets and versions.

    *layers* is :func:`swcraft_tools.trace.link_sites_of_state`'s. A member at any version counts (``None``: a bare
    id or a suffix that is no version), and so does one held by an external stub; an element-form member names no
    requirement. ``swcraft links view``'s links and Apply's linked elements both read this one map, so the tab's
    rows and Apply's re-check agree on which elements link a requirement.
    """
    found: dict[str, set[tuple[TargetAddress, int | None]]] = {}
    for layer, element, site in link_sites_of_state(layers):
        if is_element_form(site.value):
            continue
        parsed = parse_link(site.value)
        found.setdefault(parsed.id, set()).add((site_target(layer, element, site), parsed.version))
    return found


def document_of(requirement: Requirement) -> str | None:
    """Return the requirement's document: ``document.strip()``, an empty result being **no document**.

    Otherwise exact, case included: two spellings are two documents, so the Documents table shows a converter's
    inconsistency.
    """
    if requirement.document is None:
        return None
    value = requirement.document.strip()
    return value or None


# ---------------------------------------------------------------------------
# The exact JSON dump
# ---------------------------------------------------------------------------


def dump_json(value: Any, **options: Any) -> str:
    """Return ``json.dumps`` of *value* with every integer written exactly, whatever its width.

    ``json`` refuses an integer wider than the process's digit limit; such an integer is swapped for a placeholder
    before the dump and its exact digits put back after.
    """
    wide: list[int] = []

    def swap(item: Any) -> Any:
        if isinstance(item, bool):
            return item
        if isinstance(item, int) and item.bit_length() >= SAFE_INTEGER_BITS:
            wide.append(item)
            return f"\x00wide-integer-{len(wide) - 1}\x00"
        if isinstance(item, Mapping):
            return {key: swap(entry) for key, entry in item.items()}
        if isinstance(item, (list, tuple)):
            return [swap(entry) for entry in item]
        return item

    text = json.dumps(swap(value), **options)
    for number, item in enumerate(wide):
        text = text.replace(f'"\\u0000wide-integer-{number}\\u0000"', exact_decimal(item))
    return text


def canonical_digest(value: Any) -> str:
    """Return ``sha256:`` over the canonical JSON of *value*: sorted keys, no spaces, non-ASCII kept, UTF-8."""
    text = dump_json(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return f"sha256:{hashlib.sha256(text.encode('utf-8')).hexdigest()}"


# ---------------------------------------------------------------------------
# The ambiguity refusal
# ---------------------------------------------------------------------------

#: The error findings that refuse a link reader: the duplicate identities a target address or a
#: requirement id is built from. With two components of one name, an address names neither.
STOPPING_RULES: frozenset[str] = frozenset(
    {
        "name.duplicate-swc",
        "name.duplicate-port",
        "name.duplicate-runnable",
        "name.duplicate-interface",
        "name.duplicate-component-type",
        "name.duplicate-requirement",
        "composition.duplicate-name",
        "task.duplicate-name",
        "hardware.duplicate-name",
    }
)


class AmbiguousIdentityError(TraceExperimentError):
    """The model has a duplicate identity a target address or a requirement id is built from."""

    def __init__(self, rules: Sequence[str], count: int, *, refused: str, naming: str) -> None:
        self.rules = tuple(rules)
        self.count = count
        super().__init__(
            f"{refused} is refused: the model has {count} ambiguous identit{'y' if count == 1 else 'ies'} "
            f"({', '.join(self.rules)}), so {naming} could name more than one element "
            "(run swcraft check-model to see them)"
        )


def refuse_ambiguous_identities(result: ConsistencyResult, *, refused: str, naming: str) -> None:
    """Raise :class:`AmbiguousIdentityError` when an error finding of a :data:`STOPPING_RULES` rule is present.

    Its sentence says what is *refused* and what of it, *naming*, could name more than one element.
    """
    stopping = [record for record in result.records if record.rule in STOPPING_RULES]
    if stopping:
        raise AmbiguousIdentityError(
            sorted({record.rule for record in stopping}), len(stopping), refused=refused, naming=naming
        )
