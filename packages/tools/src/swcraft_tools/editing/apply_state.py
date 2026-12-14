"""What pass B holds while it applies one operation: the walk's cursor, the run and the identity history.

:mod:`~swcraft_tools.editing.apply` fills these and decides; :mod:`~swcraft_tools.editing.refusal_advice` reads them to
word a refusal. Nothing here refuses anything.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, NamedTuple

from swcraft_tools.editing import registry as reg
from swcraft_tools.editing.address import Address, PathStep

__all__ = [
    "ApplyRun",
    "Cursor",
    "IdentityHistory",
    "MembershipChange",
    "element_address",
    "prefix_address",
    "step_below",
]


class IdentityHistory:
    """What this change set has already created and removed, by address.

    Keyed by the whole address; :class:`~swcraft_tools.editing.address.MemberStep`
    hashes on the canonical identity, so the ban is about identity, not about JSON
    spelling (key order).
    """

    def __init__(self) -> None:
        #: How many times each: a ``whole_value`` list may hold two equal members.
        self._created: Counter[tuple[str, str | None, tuple[PathStep, ...]]] = Counter()
        self._removed: Counter[tuple[str, str | None, tuple[PathStep, ...]]] = Counter()

    @staticmethod
    def _key(address: Address) -> tuple[str, str | None, tuple[PathStep, ...]]:
        return (address.layer, address.element, address.path)

    def has_created(self, address: Address) -> bool:
        """Whether this change set created what *address* names, so the baseline does not hold it."""
        return self.times_created(address) > 0

    def times_created(self, address: Address) -> int:
        return self._created[self._key(address)]

    def times_removed(self, address: Address) -> int:
        return self._removed[self._key(address)]

    def record(self, operation: str, address: Address) -> None:
        """Keep what an accepted *operation* did at *address*, an exempt member's too: the refusal texts ask for it."""
        target = self._created if operation == "create" else self._removed
        target[self._key(address)] += 1


@dataclass
class Cursor:
    """Where the walk stands: the value, and what the registry says it is."""

    value: Any
    kind: reg.ElementKindDescriptor | None = None
    collection: reg.CollectionDescriptor | None = None
    #: The list collection the value is a member of, after a member step: lets
    #: a field step tell an identity field from any other immutable field.
    member_of: reg.CollectionDescriptor | None = None
    #: The index of the path's outermost step into a ``whole_value`` list, kept below it: everything inside
    #: that member is its identity, so a change of it is a change of that member.
    whole_value_at: int | None = None
    #: The index of the path's outermost step into an optional object the element does not hold, kept below it.
    absent_at: int | None = None


@dataclass(frozen=True)
class ApplyRun:
    """What applying one operation reads: its address, the identity history, the registry."""

    address: Address
    history: IdentityHistory
    registry: reg.Registry


def element_address(address: Address) -> Address:
    """The element half of *address* — the target a miss on the element names."""
    return Address(layer=address.layer, element=address.element)


def prefix_address(address: Address, index: int) -> Address:
    """*address* truncated after the step at *index* — the target that is absent.

    The step that missed is included: a ``create`` at exactly this address is
    what would supply it.
    """
    return Address(layer=address.layer, element=address.element, path=address.path[: index + 1])


def step_below(at: Address, step: PathStep) -> Address:
    """The address *step* leads to from *at*."""
    return Address(layer=at.layer, element=at.element, path=(*at.path, step))


class MembershipChange(NamedTuple):
    """What a whole-collection replacement would change of the entries that are there.

    Of two equal members that arrive or go, each is an entry here.

    Attributes:
        added: the entries only the replacement holds; one the collection holds already is not among them.
        removed: the entries only the collection holds.
        repeated: the replacement states a member twice in a list that holds one once.
        code: the refusal's code: ``immutable-field`` where identities are both gone and arrived, else
            ``schema-violation``.
    """

    added: list[PathStep]
    removed: list[PathStep]
    repeated: bool
    code: str
