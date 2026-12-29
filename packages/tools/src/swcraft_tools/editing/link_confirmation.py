"""The links an ``update`` of a requirement's version with ``confirm_links`` adds.

The server adds the confirming operations after the client's, each a delta row
marked ``origin: "server"``:

* for every ``satisfies`` member naming the requirement at another version or at
  none, a ``remove`` of it and a ``create`` of ``<id>@<new>`` in the same list;
* only the ``remove`` when ``<id>@<new>`` is already in that list or an earlier
  server row creates it.

The new version may equal the current one (the re-import case). The links are
read off the **baseline**.

**Refused** ``schema-violation`` before staging: the flag on any other address or
on a value that is not a positive integer, and a flagged update of a requirement
whose version another update of the set also states.

**What it does not reach.** A member whose suffix is not a version, an
element-form member and a ``derived_from`` member are left alone. A member the
client removes (itself or with its holder; addresses compared reduced) is the
client's; one client remove covers **one** occurrence of a multiset member. A
missing requirement is pass B's refusal. A stale member the client's own
operations create is not confirmed and stays a warning of the staged model.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from swcraft_tools.editing import registry as reg
from swcraft_tools.editing.address import Address, FieldStep, MemberStep, reduce_address
from swcraft_tools.editing.dependents import covered
from swcraft_tools.editing.protocol import (
    ChangeOperation,
    CreateOperation,
    RemoveOperation,
    UpdateOperation,
    is_positive_int,
)
from swcraft_tools.link_identity import site_target
from swcraft_tools.trace import LinkSite, is_element_form, link_sites_of_state, parse_link, site_kind_layer, stale_link
from swcraft_tools.trace_address import TargetAddress

__all__ = ["LinkConfirmationNotApplicable", "VersionStatedTwice", "link_confirmations"]

#: The field a link list is.
_LINK_FIELD = "satisfies"

#: A component member's kind -> the component's collection holding it.
_OWNED_FIELDS: Mapping[str, str] = {"port": "ports", "runnable": "runnables"}


class LinkConfirmationNotApplicable(ValueError):
    """``confirm_links`` on an update it does not apply to: anything but a requirement's ``version``."""

    def __init__(self, address: Address) -> None:
        super().__init__(self._message(address))
        self.address = address

    @staticmethod
    def _message(address: Address) -> str:
        return (
            "confirm_links applies to the update of a requirement's version ({'layer': 'requirements', "
            "'element': ..., 'path': [{'field': 'version'}]}) with the new version, a positive integer, as the "
            "value; confirm a single link by removing it and creating the new one"
        )


class VersionStatedTwice(LinkConfirmationNotApplicable):
    """A flagged update of a requirement whose version another update of the same change set also states."""

    @staticmethod
    def _message(address: Address) -> str:
        return (
            f"confirm_links: this change set states requirement {address.element!r}'s version more than once; "
            "state the new version in one update and flag that one"
        )


def _applies(operation: UpdateOperation) -> bool:
    address = operation.address
    return (
        address.layer == "requirements"
        and tuple(address.path) == (FieldStep("version"),)
        and is_positive_int(operation.value)
    )


def _protocol_address(target: TargetAddress) -> Address:
    """The protocol address of the element or member *target* names, where its ``satisfies`` list is."""
    layer = site_kind_layer(target.kind)
    if target.owner is not None:
        return Address(
            layer=layer,
            element=target.owner,
            path=(FieldStep(_OWNED_FIELDS[target.kind]), MemberStep(target.name)),
        )
    return Address(layer=layer, element=target.name)


def _list_address(layer: str, element: Any, site: LinkSite) -> Address:
    """The address of the ``satisfies`` list *site* sits in: its holder's."""
    holder = _protocol_address(site_target(layer, element, site))
    return Address(layer=holder.layer, element=holder.element, path=(*holder.path, FieldStep(_LINK_FIELD)))


def link_confirmations(
    snapshot: Any, operations: Sequence[ChangeOperation], *, registry: reg.Registry | None = None
) -> tuple[ChangeOperation, ...]:
    """The server's removes and creates for every ``confirm_links`` update among *operations*, in their order.

    They run after the client's operations, and after the removals a
    ``with_dependents`` remove adds (the engine appends them in that order:
    dependents, links, repairs). The link sites are read off the baseline
    *snapshot* (``snapshot.state``), in :func:`~swcraft_tools.trace.link_sites_of_state`'s
    order — the contract's layer order, then the element's, then the file's —
    and for each site to confirm the ``remove`` comes before the ``create``.

    Raises:
        LinkConfirmationNotApplicable: the flag on an update that is not of a
            requirement's ``version`` to a positive integer.
        VersionStatedTwice: a flagged update of a requirement whose version
            another update of the set also states (a subclass of the above).
    """
    registry = reg.or_current(registry)
    flagged = _flagged_updates(operations)
    if not flagged:
        return ()
    _check_version_stated_once(flagged, operations)
    client = _client_operations(operations, registry)
    sites, held = _sites_to_confirm(snapshot, flagged)

    added: list[ChangeOperation] = []
    confirmation = _Confirmation(registry, client, sites, held, added)
    # The confirmation carries the registry; the block binds the same one as the
    # ambient kernel registry, so a callee that resolves it agrees.
    with reg.kernel_context(registry):
        for operation in flagged:
            _confirm_flagged(confirmation, operation)
    return tuple(added)


@dataclass(frozen=True)
class _ClientOperations:
    """The client's removes, the occurrences they still take away, and its creates, reduced.

    Confirming the flagged updates decrements :attr:`remaining` and adds the confirmations' creates to :attr:`created`.
    """

    removed: list[Address]
    remaining: Counter[Address]
    created: set[Address]


@dataclass(frozen=True)
class _Confirmation:
    """What confirming each flagged update reads, and the list its operations are appended to."""

    registry: reg.Registry
    client: _ClientOperations
    sites: list[tuple[LinkSite, Address]]
    held: dict[Address, set[str]]
    added: list[ChangeOperation]


def _flagged_updates(operations: Sequence[ChangeOperation]) -> list[UpdateOperation]:
    """Return the flagged updates, refusing one the flag does not apply to."""
    flagged = [
        operation for operation in operations if isinstance(operation, UpdateOperation) and operation.confirm_links
    ]
    for operation in flagged:
        if not _applies(operation):
            raise LinkConfirmationNotApplicable(operation.address)
    return flagged


def _check_version_stated_once(flagged: list[UpdateOperation], operations: Sequence[ChangeOperation]) -> None:
    """Refuse a flagged update of a requirement whose version another update also states."""
    for operation in flagged:
        stating = [
            other
            for other in operations
            if isinstance(other, UpdateOperation)
            and (other.address.layer, other.address.element) == ("requirements", operation.address.element)
            and tuple(other.address.path) in ((), (FieldStep("version"),))
        ]
        if len(stating) > 1:
            raise VersionStatedTwice(operation.address)


def _client_operations(operations: Sequence[ChangeOperation], registry: reg.Registry) -> _ClientOperations:
    """Return the client's own removes and creates, reduced."""
    removed = [
        reduce_address(operation.address, registry=registry)
        for operation in operations
        if isinstance(operation, RemoveOperation)
    ]
    # A client remove of a member takes one occurrence of it; a remove of what holds the list takes them all.
    remaining = Counter(removed)
    created = {
        reduce_address(operation.address, registry=registry)
        for operation in operations
        if isinstance(operation, CreateOperation)
    }
    return _ClientOperations(removed, remaining, created)


def _sites_to_confirm(
    snapshot: Any, flagged: list[UpdateOperation]
) -> tuple[list[tuple[LinkSite, Address]], dict[Address, set[str]]]:
    """Return the baseline's sites naming a flagged requirement, and the values each list holds."""
    requirements = {operation.address.element for operation in flagged}
    # Each site naming a flagged requirement, with the address of its list, computed once.
    sites = [
        (site, _list_address(layer, element, site))
        for layer, element, site in link_sites_of_state(snapshot.state.layers)
        if not is_element_form(site.value) and parse_link(site.value).id in requirements
    ]
    held: dict[Address, set[str]] = {}
    for site, holder in sites:
        held.setdefault(holder, set()).add(site.value)
    return sites, held


def _confirm_flagged(confirmation: _Confirmation, operation: UpdateOperation) -> None:
    """Append the removes and creates that confirm one flagged update's links."""
    registry = confirmation.registry
    remaining = confirmation.client.remaining
    created = confirmation.client.created
    requirement = operation.address.element
    version = operation.value
    confirmed = f"{requirement}@{version}"
    for site, holder in confirmation.sites:
        if parse_link(site.value).id != requirement:
            continue
        if stale_link(site.value, {requirement: [version]}) is None:
            continue
        old = reduce_address(replace(holder, path=(*holder.path, MemberStep(site.value))), registry=registry)
        new = reduce_address(replace(holder, path=(*holder.path, MemberStep(confirmed))), registry=registry)
        if remaining[old] > 0:
            # The client's own remove takes this occurrence away: the link is theirs.
            remaining[old] -= 1
            continue
        if covered(old, [other for other in confirmation.client.removed if len(other.path) < len(old.path)]):
            # The client removes the element or member holding the list.
            continue
        confirmation.added.append(RemoveOperation(old))
        if confirmed in confirmation.held[holder] or new in created:
            continue
        created.add(new)
        confirmation.added.append(CreateOperation(address=new, value=confirmed))
