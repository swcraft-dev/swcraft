"""Undo the termination handling re-freeze in generated ARXML, component by component.

The model refuses a component whose behaviour is emitted and that sets no
``handle_termination_and_restart`` (``rule:swc.undeclared-termination-and-restart``). Every
committed model tree the repository owns therefore declares ``no_support`` on each such component,
and the writer emits one more line into each one's ``SWC-INTERNAL-BEHAVIOR``:
``<HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>``, after ``EVENTS``.

The byte-identity records keep the digests they recorded before that change. Each one compares
:func:`strip_added_termination`'s output instead of the writer's bytes: the helper removes exactly
that one line from the behaviour of each **named** component and nothing else, so the claim a
record makes -- *this change moved no other byte* -- survives without a re-recording.

**It selects by component, never by tag.** ``fixtures/handle_termination_and_restart`` declares a
value on three of its components on purpose, and those lines are part of its own record; a helper
that removed every such line would erase them too. The behaviour is found by its ``SHORT-NAME``,
``{swc}_InternalBehavior``, and the helper fails -- rather than passing silently -- when a named
component's behaviour is missing, carries no such line, carries two, or carries another value.

It is a text substitution on whole lines, never an XML re-serialization, so every byte it keeps is
the writer's own.

**The UUIDs given to a committed tree** are reversed the same way by :func:`strip_added_uuids`, exactly rather
than by count: the expected ``UUID`` attributes are read off the tree's committed model, each at the
``SHORT-NAME`` path the writer places its holder at, and each must be found there holding exactly the model's
value before that one attribute is removed from its start tag.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import cache
from typing import Any

from fidelity_strip_support import strip_fidelity
from lxml import etree
from repo_paths import REPO_ROOT
from swcraft_tools.diagnostics import FIELD, MEMBER, SubjectStep
from swcraft_tools.element_identity import UUID_FIELD
from swcraft_tools.model_registry import current_registry
from swcraft_tools.model_view import as_view
from swcraft_tools.schema import Composition, Connector, SWComponent
from swcraft_tools.validator import element_uuid_nodes, written_member_paths
from swcraft_tools.writer.arxml_generation.naming import HOME_PACKAGE, home_of

#: The one line the re-freeze added to each named component's behaviour.
ADDED_LINE = re.compile(rb"^[ \t]*<HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>\r?\n")

#: Any ``HANDLE-TERMINATION-AND-RESTART`` line, whatever its value.
ANY_LINE = re.compile(rb"^[ \t]*<HANDLE-TERMINATION-AND-RESTART>")

_OPEN = re.compile(rb"^[ \t]*<SWC-INTERNAL-BEHAVIOR>")
_CLOSE = re.compile(rb"^[ \t]*</SWC-INTERNAL-BEHAVIOR>")
_SHORT_NAME = re.compile(rb"^[ \t]*<SHORT-NAME>([^<]*)</SHORT-NAME>")

#: The components each committed model tree was given ``no_support`` on by the re-freeze,
#: keyed by the tree's path from the repository root. The
#: template declares a value on every component already, and ``handle_termination_and_restart``'s
#: ``SilentSwc`` is the fixture about the absence, so neither is here.
#: ``test_termination_refreeze.py`` asserts each set equals the tree's ``no_support`` components.
TERMINATION_ADDED: dict[str, frozenset[str]] = {
    "examples/basic/model": frozenset({"ExampleConsumerSWC", "ExampleSWC"}),
    "packages/tools/tests/fixtures/access_points/model": frozenset({"AccessSwc", "ServerSwc"}),
    "packages/tools/tests/fixtures/compatible_interfaces/model": frozenset(
        {"Actuator", "Controller", "Display", "Relay", "Sensor"}
    ),
    "packages/tools/tests/fixtures/component_exchange/model": frozenset({"ActuatorSwc", "SensorSwc"}),
    "packages/tools/tests/fixtures/compositions/model": frozenset({"Beta", "Consumer", "Gamma"}),
    "packages/tools/tests/fixtures/diagrams/model": frozenset({"Controller", "DiagServer", "Logger", "Sensor"}),
    "packages/tools/tests/fixtures/hardware/model": frozenset({"Alpha", "Beta"}),
    "packages/tools/tests/fixtures/init_values/model": frozenset({"SignalsSwc"}),
    "packages/tools/tests/fixtures/interface_compatibility/model": frozenset(
        {"Actuator", "Controller", "Display", "Sensor"}
    ),
    "packages/tools/tests/fixtures/operation_events/model": frozenset({"ServerSwc"}),
    "packages/tools/tests/fixtures/recorded_oracles/impact_model": frozenset({"Shared", "SpeedControl", "SpeedSensor"}),
    "packages/tools/tests/fixtures/safety/model": frozenset(
        {"DiagnosticsAgent", "PlainWorker", "SpeedSensor", "TorqueLimiter"}
    ),
    "packages/tools/tests/fixtures/showcase/model": frozenset(
        {"BrakeController", "BrakeTemperatureSensor", "DiagnosticManager", "InstrumentCluster", "VehicleStateManager"}
    ),
}


class TerminationStripError(AssertionError):
    """A named component's behaviour does not carry exactly the one added line."""


def strip_added_termination(data: bytes, components: Iterable[str]) -> bytes:
    """Remove the added ``NO-SUPPORT`` line from each named component's behaviour.

    Raises :class:`TerminationStripError` when a named component has no behaviour in *data*,
    when its behaviour carries no ``HANDLE-TERMINATION-AND-RESTART`` line or more than one, or
    when the one it carries is not ``NO-SUPPORT``. A component not named is left untouched,
    whatever it declares.
    """
    wanted = {f"{name}_InternalBehavior".encode() for name in components}
    lines = data.splitlines(keepends=True)
    kept: list[bytes] = []
    seen: dict[bytes, list[bytes]] = {}
    current: bytes | None = None
    expect_name = False
    for line in lines:
        if expect_name:
            expect_name = False
            match = _SHORT_NAME.match(line)
            if match and match.group(1) in wanted:
                current = match.group(1)
                if current in seen:
                    raise TerminationStripError(f"{current.decode()} is emitted twice")
                seen[current] = []
        if _OPEN.match(line):
            expect_name = True
        elif _CLOSE.match(line):
            current = None
        elif current is not None and ANY_LINE.match(line):
            seen[current].append(line)
            continue
        kept.append(line)
    for behavior in sorted(wanted):
        found = seen.get(behavior)
        name = behavior.decode()
        if found is None:
            raise TerminationStripError(f"no SWC-INTERNAL-BEHAVIOR named {name}")
        if len(found) != 1:
            raise TerminationStripError(f"{name} carries {len(found)} HANDLE-TERMINATION-AND-RESTART lines, not one")
        if not ADDED_LINE.match(found[0]):
            raise TerminationStripError(f"{name} carries {found[0].strip().decode()}, not NO-SUPPORT")
    return b"".join(kept)


def strip_tree(tree: str, data: bytes) -> bytes:
    """:func:`strip_added_termination` over the components *tree* was given the value on."""
    return strip_added_termination(data, TERMINATION_ADDED[tree])


def strip_recorded(tree: str, artifact: str, data: bytes) -> bytes:
    """The bytes a byte-identity record compares for *tree*'s generated *artifact*.

    An ARXML artifact (``arxml-4.2.2``, ``arxml-4.3.0``) is first stripped of the UUIDs given to a tree of
    :data:`UUIDS_ADDED` (:func:`strip_uuids_where_added`, which also refuses a ``UUID`` in any other tree's output),
    then mapped back through the writer-fidelity harness (``fidelity_strip_support.strip_fidelity``, whose identity
    over every committed tree ``test_fidelity_strip_support.py`` gates), then -- for a tree the re-freeze gave the
    value to -- stripped of the added termination lines. The newest change is undone first, so each reversal reads
    the document it was written against and every record keeps the digest it recorded before the three changes.
    Every other artifact is returned unchanged -- none of the changes reaches another generator -- and a tree
    outside :data:`TERMINATION_ADDED` (the ``init`` template) gets no termination strip: it declared its termination
    values before that re-freeze.
    """
    if not artifact.startswith("arxml"):
        return data
    data = strip_fidelity(strip_uuids_where_added(tree, data))
    if tree not in TERMINATION_ADDED:
        return data
    return strip_tree(tree, data)


# ---------------------------------------------------------------------------
# The UUIDs given to a committed tree
# ---------------------------------------------------------------------------

#: The committed model trees given UUIDs by ``swcraft uuid assign`` -- run on the tree, or for a partial layer set on a
#: minimally completed copy whose added ``uuid`` lines alone were kept -- by their path from the repository root. The
#: other tests' data trees (``repo_paths.DATA_FIXTURE_ROOTS``) hold UUIDs too; no byte-identity record reads them.
UUIDS_ADDED: frozenset[str] = frozenset(
    {
        "examples/basic/model",
        *(
            f"packages/tools/tests/fixtures/{tree}/model"
            for tree in (
                "access_forms",
                "access_points",
                "compatible_interfaces",
                "component_exchange",
                "compositions",
                "data_description",
                "data_events",
                "diagram_collisions",
                "diagrams",
                "exclusive_areas",
                "init_values",
                "inter_runnable_variables",
                "interface_compatibility",
                "operation_events",
                "showcase",
            )
        ),
    }
)

#: The attribute the writer writes a stated ``uuid`` as.
UUID_ATTRIBUTE = "UUID"

#: A ``UUID`` attribute anywhere in a document, for the trees outside :data:`UUIDS_ADDED`.
_ANY_UUID = re.compile(rb"\s" + UUID_ATTRIBUTE.encode() + rb'="')


class UuidStripError(AssertionError):
    """A document's ``UUID`` attributes are not exactly the ones its model states, each at its holder."""


def strip_uuids_where_added(tree: str, data: bytes) -> bytes:
    """Return *data* through :func:`strip_added_uuids` for a tree of :data:`UUIDS_ADDED`, else unchanged.

    Raises :class:`UuidStripError` when a tree outside the table carries any ``UUID`` attribute: a tree given UUIDs
    is added to the table, never passed through unchecked.
    """
    if tree in UUIDS_ADDED:
        return strip_added_uuids(data, tree)
    if _ANY_UUID.search(data):
        raise UuidStripError(f"{tree} is not in UUIDS_ADDED, yet its ARXML carries a UUID attribute")
    return data


def strip_added_uuids(data: bytes, tree: str) -> bytes:
    """Remove from *data* exactly the ``UUID`` attributes the committed model at *tree* states, each at its holder.

    Every ``uuid`` of the model (:func:`expected_uuids`) must be the ``UUID`` of exactly one element of *data*, the
    one at its ``SHORT-NAME`` path, and every ``UUID`` of *data* must be one of them; that one attribute is then
    removed from its holder's start tag, every other byte kept.

    Raises:
        UuidStripError: a stated UUID missing at its path or held with another value there, an attribute at any
            other path (two values swapped between holders included), or one left after the expected are removed.
    """
    expected = expected_uuids(tree)
    lines = data.splitlines(keepends=True)
    found: dict[tuple[str, ...], tuple[str, int]] = {}
    for node in etree.fromstring(data).iter():
        if not isinstance(node.tag, str) or UUID_ATTRIBUTE not in node.attrib:
            continue
        path = _short_name_path(node)
        if path in found:
            raise UuidStripError(f"two holders of a UUID at {'/'.join(path)}")
        found[path] = (node.get(UUID_ATTRIBUTE), node.sourceline)
    for path, value in sorted(expected.items()):
        if path not in found:
            raise UuidStripError(f"no UUID at {'/'.join(path)}, where the model states {value!r}")
        if found[path][0] != value:
            raise UuidStripError(f"{'/'.join(path)} holds the UUID {found[path][0]!r}, the model states {value!r}")
    unexpected = sorted(set(found) - set(expected))
    if unexpected:
        raise UuidStripError(f"a UUID the model states at no such path: {', '.join('/'.join(p) for p in unexpected)}")
    for path, (value, line_number) in found.items():
        lines[line_number - 1] = _without_attribute(lines[line_number - 1], value, path)
    stripped = b"".join(lines)
    # The element walk above sees attributes alone: this catches the attribute's text in a comment or a value.
    if _ANY_UUID.search(stripped):
        raise UuidStripError("a UUID attribute is left after the stated ones were removed")
    return stripped


@cache
def expected_uuids(tree: str) -> dict[tuple[str, ...], str]:
    """Return every ``uuid`` the committed model at *tree* states, keyed by its holder's ``SHORT-NAME`` path.

    The holders are the validator's walk of the kinds declaring ``uuid`` (``validator.element_uuid_nodes``) in the
    layers the writer emits (``arxml_bound``; a task's UUID is a model identity no document carries); an
    element's path is its home package, its ``package`` and its name, a connector's its composition's path and its
    name; a member's path below its element is ``validator.written_member_paths``' for a behaviour member, else the
    names of the members its walk passes through. A node whose path that rule cannot name raises. An external component
    stub (``external: true``) and its ports are left out: the writer emits no element for them, so the values they
    hold have no place in the document.
    """
    registry = current_registry()
    view = as_view(REPO_ROOT / tree)
    roots = [composition for composition in view.elements("compositions") if getattr(composition, "root", False)]
    compositions = {composition.name: composition for composition in view.elements("compositions")}
    expected: dict[tuple[str, ...], str] = {}
    for layer in registry.layers_declaring(UUID_FIELD):
        if not registry.layer(layer).arxml_bound:
            continue
        for element in view.elements(layer):
            walked = element_uuid_nodes(layer, element, registry)
            if walked is None or getattr(element, "external", False) is True:
                continue
            head = _element_path(layer, element, compositions, roots)
            behaviour = {id(member): path for member, path in written_member_paths(element)}
            for steps, _place, node in walked[1]:
                value = getattr(node, UUID_FIELD)
                if value is None:
                    continue
                below = behaviour[id(node)] if id(node) in behaviour else _named_steps(steps, tree)
                path = (*head, *below)
                if path in expected:
                    raise UuidStripError(f"two holders of {tree} are placed at {'/'.join(path)}")
                expected[path] = value
    return expected


def _element_path(
    layer: str, element: Any, compositions: dict[str, Composition], roots: list[Composition]
) -> tuple[str, ...]:
    """Return the ``SHORT-NAME`` path the writer places the top-level *element* of *layer* at."""
    if isinstance(element, Connector):
        if element.composition is None and len(roots) != 1:
            raise UuidStripError(f"connector {element.name} names no composition and the model has no one root")
        owner = roots[0] if element.composition is None else compositions[element.composition]
        return (*_element_path(layer, owner, compositions, roots), element.name)
    if isinstance(element, SWComponent | Composition):
        home = HOME_PACKAGE.COMPONENT_TYPES
    elif layer == "interfaces":
        home = HOME_PACKAGE.PORT_INTERFACES
    else:
        home = home_of(element)
    package = getattr(element, "package", None)
    return (*home.value.split("/"), *(() if package is None else (package,)), element.name)


def _named_steps(steps: tuple[SubjectStep, ...], tree: str) -> tuple[str, ...]:
    """Return the member names *steps* pass through, the path below the element of a member outside a behaviour."""
    names: list[str] = []
    for step in steps:
        if step.kind == FIELD:
            continue
        if step.kind != MEMBER or not isinstance(step.value, str):
            raise UuidStripError(f"{tree}: no SHORT-NAME path for the member at {steps!r}")
        names.append(step.value)
    return tuple(names)


def _short_name_path(node: Any) -> tuple[str, ...]:
    """Return the ``SHORT-NAME`` of *node* and of every ancestor that has one, from the root down."""
    path: list[str] = []
    while node is not None:
        name = next(
            (
                child.text
                for child in node
                if isinstance(child.tag, str) and etree.QName(child).localname == "SHORT-NAME"
            ),
            None,
        )
        if name is not None:
            path.append(name)
        node = node.getparent()
    return tuple(reversed(path))


def _without_attribute(line: bytes, value: str, path: tuple[str, ...]) -> bytes:
    """Return *line* with its one `` UUID="<value>"`` removed; raise unless the line holds exactly one."""
    # lxml, the writer's serializer, escapes the value: an empty element's tag is `<x` + the attribute + `/>`.
    attribute = etree.tostring(etree.Element("x", {UUID_ATTRIBUTE: value}))[len(b"<x") : -len(b"/>")]
    if line.count(attribute) != 1:
        raise UuidStripError(f"the start tag of {'/'.join(path)} does not hold {attribute.decode()!r} once")
    return line.replace(attribute, b"", 1)
