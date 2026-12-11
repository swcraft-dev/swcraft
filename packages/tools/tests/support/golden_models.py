"""The ARXML goldens, the committed fixture model roots, and the golden readers."""

from __future__ import annotations

import shutil
from pathlib import Path

from repo_paths import REPO_ROOT

#: ``packages/tools/tests/fixtures/``, where the goldens and the committed model roots live.
FIXTURES_DIR = REPO_ROOT / "packages" / "tools" / "tests" / "fixtures"

# ---------------------------------------------------------------------------
# ARXML golden helpers. Slices are addressed by ``SHORT-NAME``, never by line
# number, so an unrelated golden change cannot silently retarget a test.
# ---------------------------------------------------------------------------

GOLDEN_DIR = FIXTURES_DIR / "arxml_golden"


#: The golden name -> the model root it was generated from. ``empty`` has no entry: git tracks no
#: empty directory, so it is generated from a fresh empty tree.
GOLDEN_MODEL_ROOTS = {
    "basic-4.2.2": REPO_ROOT / "examples" / "basic" / "model",
    "composite-4.2.2": FIXTURES_DIR / "component_exchange" / "model",
}


#: A committed model tree used **in place** and deliberately **not** a golden: no committed ``.arxml``
#: is generated from it, so a golden is never regenerated to exercise something new. The same holds for
#: every ``*_MODEL_ROOT`` below. ``fixtures/init_values/README.md`` says what every element exercises.
INIT_VALUES_MODEL_ROOT = FIXTURES_DIR / "init_values" / "model"


#: The access-point model (``fixtures/access_points/README.md``): the four access containers -- a
#: by-argument read, a by-value read, a write and a call -- one runnable declaring all three lists, one
#: declaring none, one port no runnable touches, and a component with no access point at all, so the
#: marker's presence and absence are both in one generated document.
ACCESS_POINTS_MODEL_ROOT = FIXTURES_DIR / "access_points" / "model"


#: The safety model (``fixtures/safety/README.md``, whose element list ``test_validator_coexistence.py``
#: holds equal to the tree's). It carries every case of the six coexistence rules in one model -- a
#: provider below a declared level and below a derived one, a derived ``QM``
#: producing a rated element, a consumer above an element with and without a
#: measure, a measure whose text is BLANK (``safety.measure-blank``'s one
#: finding since contract ``12.4.0``), a dangling key on a sender-receiver
#: interface, a measure map on a provide port of a client-server one, and three
#: tasks: mixed and unargued, mixed and argued, homogeneous and argued anyway.
#: It mints exactly SEVENTEEN safety findings: eight from the coexistence check and nine from
#: the placement check -- each of the three ``D`` partitions on the ``B``-capability ``CORE0``,
#: ``TorqueLimiter``'s non-zero budget on the ``B``-capability ``RAM0``, ``P_Mixed``'s two
#: lower components with no argument, and ``RAM0`` below each of the three partitions. Its one
#: other cross-layer finding is ``task.instance-in-multiple-partitions`` on ``TorqueLimiter``;
#: ``test_validator_coexistence.py``'s ``TestTheComposition`` asserts both lists. Every component
#: budgets ``RAM0`` -- ``SpeedSensor`` with ``0`` -- so ``hardware.missing-budget`` stays silent
#: under ``enforcement: strict``.
SAFETY_MODEL_ROOT = FIXTURES_DIR / "safety" / "model"


#: The composition-emitter model root (``fixtures/compositions/README.md``), one of several committed
#: composition HIERARCHIES (``compatible_interfaces``, ``diagrams`` and others nest too): a root whose
#: two members are compositions, two boundary ports, three delegations across two levels, one
#: assembly connector per level, a member whose name differs from its type (``Alpha`` of type
#: ``Beta``) and an external stub.
COMPOSITIONS_MODEL_ROOT = FIXTURES_DIR / "compositions" / "model"


#: One of the two committed models whose ``connectors/`` join two **different**
#: interfaces (the other is :data:`COMPATIBLE_INTERFACES_MODEL_ROOT`, the
#: hierarchical second root below) -- a sender-receiver pair whose required side is a
#: subset by element name and a client-server pair whose required side is a
#: subset by operation name, both written in a second spelling of one data type.
#: On every other committed root the two ports of an assembly connector name one
#: interface, so the same-name short-circuit answers before the compatibility
#: predicate is asked.
#: ``fixtures/interface_compatibility/README.md`` says what every element is for.
INTERFACE_COMPATIBILITY_MODEL_ROOT = FIXTURES_DIR / "interface_compatibility" / "model"


#: The compatible-interface HIERARCHY (``fixtures/compatible_interfaces/README.md``); the root above is
#: flat because the validator's cases perturb it. It holds a ``DELEGATION-SW-CONNECTOR`` whose two
#: ports name different interfaces the standard joins, and all four compatible-but-different shapes —
#: a sender-receiver and a client-server assembly connector, and a provide and a require delegation.
COMPATIBLE_INTERFACES_MODEL_ROOT = FIXTURES_DIR / "compatible_interfaces" / "model"


#: The committed model that sets each of ``handle_termination_and_restart``'s three values once beside
#: one non-stub component that declares none (``fixtures/handle_termination_and_restart/README.md``).
#: Many other trees set the field -- ``examples/basic`` and most fixtures declare ``no_support``, the
#: agent-bench models the other two values too -- but none pairs the three with an undeclared
#: non-stub component. The writer refuses the tree as committed
#: (``rule:swc.undeclared-termination-and-restart``, for ``SilentSwc``), so a test that generates it
#: generates :func:`handle_termination_and_restart_declared_copy` instead.
HANDLE_TERMINATION_AND_RESTART_MODEL_ROOT = FIXTURES_DIR / "handle_termination_and_restart" / "model"


#: The fixture's one component that declares no value (the absence fixture).
HANDLE_TERMINATION_AND_RESTART_SILENT = "SilentSwc"


def handle_termination_and_restart_declared_copy(destination: Path) -> Path:
    """Copy the fixture to *destination* without its absence component, and return it.

    ``SilentSwc`` declares none and is refused by ``rule:swc.undeclared-termination-and-restart``, so it
    stays in the committed tree for the tests about the absence only.
    """
    shutil.copytree(HANDLE_TERMINATION_AND_RESTART_MODEL_ROOT, destination)
    (silent,) = list(destination.glob(f"swc/*/{HANDLE_TERMINATION_AND_RESTART_SILENT}.yaml"))
    silent.unlink()
    return destination


def read_golden(name: str) -> str:
    """Return a committed golden's exact text (``name`` without the extension)."""
    return (GOLDEN_DIR / f"{name}.arxml").read_text(encoding="utf-8")


def golden_slice(text: str, short_name: str, tag: str | None = None) -> str:
    """Return the element in *text* whose direct ``SHORT-NAME`` child is *short_name*.

    The returned fragment is dedented by the opening tag's own indentation, so a
    section nested six levels deep compares equal to the same section emitted at
    the top of a fresh sub-document.

    Relies on two properties of the generated format, both pinned by
    ``test_arxml_golden.py``: ``SHORT-NAME`` is always the element's first child,
    and no element is ever written in the self-closing ``<X/>`` form.

    Args:
        text: a whole ARXML document.
        short_name: the ``SHORT-NAME`` text identifying the element.
        tag: the element's tag, required only to disambiguate when one
            ``SHORT-NAME`` is carried by more than one element (an SWC and its
            ``SW-COMPONENT-PROTOTYPE`` in the composition, for instance).

    Returns:
        The element's source lines, dedented, without a trailing newline.

    Raises:
        ValueError: if no element matches, or if several do and *tag* was not
            given (or does not narrow it to one).
    """
    lines = text.splitlines()
    needle = f"<SHORT-NAME>{short_name}</SHORT-NAME>"
    matches: list[tuple[int, str, str]] = []
    for index, line in enumerate(lines):
        if line.strip() != needle or index == 0:
            continue
        opening = lines[index - 1].strip()
        if not opening.startswith("<") or opening.startswith("</"):
            continue
        open_tag = opening[1:].split(">")[0].split(" ")[0]
        indent = lines[index - 1][: len(lines[index - 1]) - len(lines[index - 1].lstrip())]
        matches.append((index - 1, open_tag, indent))

    if tag is not None:
        matches = [m for m in matches if m[1] == tag]

    if not matches:
        raise ValueError(
            f"No element with SHORT-NAME '{short_name}'"
            + (f" and tag '{tag}'" if tag else "")
            + " found in the given ARXML document."
        )
    if len(matches) > 1:
        raise ValueError(
            f"SHORT-NAME '{short_name}' is carried by {len(matches)} elements "
            f"({', '.join(sorted(m[1] for m in matches))}); pass tag= to disambiguate."
        )

    start, open_tag, indent = matches[0]
    closing = f"{indent}</{open_tag}>"
    for end in range(start + 1, len(lines)):
        if lines[end] == closing:
            return "\n".join(
                line[len(indent) :] if line.startswith(indent) else line for line in lines[start : end + 1]
            )
    raise ValueError(f"Unterminated <{open_tag}> for SHORT-NAME '{short_name}' — expected a line {closing!r}.")


# ---------------------------------------------------------------------------
# AUTOSAR version relabelling: a 4.3.0-labelled input made by relabelling a real
# 4.2.2 document, byte-identical to its twin except for the one token -- what
# "the version is not an input to the conflict policy" needs.
# ---------------------------------------------------------------------------


def relabel_arxml_version(text: str, *, source: str, target: str) -> str:
    """Return *text* with the *source* XSD filename replaced by *target*.

    Args:
        text: a whole ARXML document.
        source: the XSD filename the document currently declares.
        target: the XSD filename it should declare instead.

    Returns:
        The relabelled document.

    Raises:
        ValueError: if *source* does not occur exactly once. A silent no-op is the failure mode
            that matters here: a test relabelling nothing would assert that a 4.2.2 file reads
            like a 4.2.2 file and report a green 4.3.0 acceptance.
    """
    occurrences = text.count(source)
    if occurrences != 1:
        raise ValueError(f"Expected exactly one occurrence of {source!r} to relabel, found {occurrences}.")
    return text.replace(source, target)
