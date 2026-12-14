"""The helpers and fixtures the parts of the authorization tests share.

The parts are ``test_editing_authorization.py`` and its three ``test_editing_authorization_<subject>.py``
siblings: the addresses, snapshots, model writers and engine runs they build their cases from.
"""

from __future__ import annotations

import dataclasses
import shutil
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import editing_vector_fixtures as fixtures
import pytest
import yaml
from golden_models import SAFETY_MODEL_ROOT
from repo_paths import REPO_ROOT
from swcraft_tools.differ import diff_snapshots
from swcraft_tools.editing.address import Address, FieldStep, KeyStep, MemberStep
from swcraft_tools.editing.authorization import ApprovalDecision
from swcraft_tools.editing.delta import project_delta
from swcraft_tools.editing.protocol import DeltaEntry
from swcraft_tools.editing.safety_guard import safety_verdict
from swcraft_tools.schema import (
    Core,
    DataElement,
    Hardware,
    Memory,
    Port,
    Processor,
    Requirement,
    SRInterface,
    SWComponent,
    Task,
)
from swcraft_tools.snapshot import ModelSnapshot, load_snapshot
from swcraft_tools.validator import check_cross_layer_consistency

#: The authorization tests a scan of "this family" reads whole: the four parts, then this module.
AUTHORIZATION_FAMILY: tuple[Path, ...] = (
    *(
        Path(__file__).resolve().parents[1] / name
        for name in (
            "test_editing_authorization.py",
            "test_editing_authorization_outcome.py",
            "test_editing_authorization_minting.py",
            "test_editing_authorization_capability_partition.py",
        )
    ),
    Path(__file__).resolve(),
)


def terse_step(step: str | dict[str, Any]) -> Any:
    """One terse path step: a string is a field, ``{key}`` a map key, ``{member}`` a list member."""
    if isinstance(step, str):
        return FieldStep(step)
    if "member" in step:
        return MemberStep(step["member"])
    return KeyStep(step["key"])


def terse_address(layer: str, element: str | None = None, *path: str | dict[str, Any]) -> Address:
    """``{layer, element?, path?}`` from a terse spelling: a string is a field."""
    return Address(layer=layer, element=element, path=tuple(terse_step(step) for step in path))


def delta_entry(operation: str, address: Address, *, before: Any = None, after: Any = None) -> DeltaEntry:
    """One delta entry of *operation* at *address*."""
    return DeltaEntry(operation=operation, address=address, before=before, after=after)


SWC = terse_address("swc", "ExampleSWC")


#: The vector whose seed declares ``CORE1`` beside ``CORE0``, so a widening of
#: ``RAM0.accessible`` is legal rather than ``hardware.accessible-undeclared-core``.
ACCESSIBLE_VECTOR = "update-memory-accessible-and-threshold"


def baseline_snapshot(hardware: Iterable[Hardware] = (), **layers: Any) -> ModelSnapshot:
    """A baseline snapshot carrying *hardware* and whatever else a case declares."""
    empty: dict[str, Any] = {
        field.name: []
        for field in dataclasses.fields(ModelSnapshot)
        if field.default is dataclasses.MISSING
        and field.default_factory is dataclasses.MISSING
        and field.name != "hardware"
    }
    return ModelSnapshot(**{**empty, **layers, "hardware": hardware})  # type: ignore[arg-type]


def baseline_requirement(requirement_id: str, *, asil: str | None = None) -> Requirement:
    """A baseline requirement, for the two shapes that resolve one.

    The guard reads a requirement's own level, and an unlevelled one allocates
    nothing, so a case expecting a verdict puts the requirement in the baseline.
    """
    return Requirement(
        id=requirement_id,
        title=f"{requirement_id} title",
        description=f"The system shall satisfy {requirement_id}.",
        asil=asil,
        version=1,
        source="architecture",
    )


def baseline_component(
    name: str, *, asil: str | None = None, ports: Iterable[Port] = (), satisfies: Iterable[str] = ()
) -> SWComponent:
    """A baseline component carrying its links in *satisfies*.

    A link on no declared component allocates nothing, so an unlink case puts
    the component in the baseline.
    """
    return SWComponent(name=name, type="application", asil=asil, ports=list(ports), satisfies=list(satisfies))


#: The committed demo project's model root, which has not adopted ASIL: no
#: ``asil``, no ``measures`` and no ``coexistence``, so it is the oracle for the
#: guard's silence rather than a fixture built to be silent.
EXAMPLES_BASIC_MODEL = REPO_ROOT / "examples" / "basic" / "model"


def write_yaml(path: Path, document: dict[str, Any]) -> None:
    """Write *document* to *path* as YAML, creating its directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")


def read_yaml(path: Path) -> dict[str, Any]:
    """The YAML document at *path*."""
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def root_members(root: Path, mutate: Callable[[list[dict[str, Any]]], None]) -> None:
    """Edit the root composition's ``members``, wherever the root composition is.

    A component added or removed without it leaves a ``check-model`` finding.
    """
    for path in sorted((root / "compositions").glob("*.yaml"), key=lambda p: p.as_posix()):
        document = read_yaml(path)
        if document.get("root"):
            mutate(document.setdefault("members", []))
            write_yaml(path, document)
            return
    raise AssertionError(f"no root composition under {root.as_posix()}")


def write_component(root: Path, document: dict[str, Any]) -> None:
    """Write a new component into ``swc/safety/`` and stand it in the root."""
    write_yaml(root / "swc" / "safety" / f"{document['name']}.yaml", document)
    root_members(root, lambda members: members.append({"name": document["name"], "type": document["name"]}))


def remove_component(name: str) -> Callable[[Path], None]:
    """Delete a component file and withdraw its member from the root composition."""

    def edit(root: Path) -> None:
        for path in (root / "swc").rglob(f"{name}.yaml"):
            path.unlink()
        root_members(root, lambda members: members.__setitem__(slice(None), [m for m in members if m["name"] != name]))

    return edit


def remove_file(relative: str) -> Callable[[Path], None]:
    """Delete one element file, named by its POSIX path under the model root."""

    def edit(root: Path) -> None:
        (root / relative).unlink()

    return edit


def delta_over(
    tmp_path: Path, source: Path, edit: Callable[[Path], None]
) -> tuple[list[DeltaEntry], ModelSnapshot, ModelSnapshot]:
    """The delta *edit* produces over a copy of *source*, the baseline it is classified against and the staged model."""
    root = tmp_path / "model"
    shutil.copytree(source, root)
    baseline = load_snapshot(str(root))
    edit(root)
    staged = load_snapshot(str(root))
    delta = project_delta(diff_snapshots(baseline, staged), baseline=baseline, staged=staged)
    return delta, baseline, staged


def safety_fixture_delta(
    tmp_path: Path, edit: Callable[[Path], None]
) -> tuple[list[DeltaEntry], ModelSnapshot, ModelSnapshot]:
    """:func:`delta_over` against the committed coexistence fixture."""
    return delta_over(tmp_path, SAFETY_MODEL_ROOT, edit)


def sr_interface(name: str, **levels: str | None) -> SRInterface:
    """A sender-receiver interface declaring one ``uint8`` element per keyword, valued its ``asil``."""
    return SRInterface(
        name=name,
        kind="sender_receiver",
        data_elements=[
            DataElement(name=element, implementation_type="uint8", asil=level) for element, level in levels.items()
        ],
    )


def component_port(name: str, direction: str, interface: str, measures: dict[str, str] | None = None) -> Port:
    """One port of a hand-built component."""
    return Port(name=name, direction=direction, interface=interface, measures=dict(measures or {}))


def model_task(name: str, *, coexistence: str = "", runnables: Iterable[dict[str, str]] = ()) -> Task:
    """One task of a hand-built model, with or without its argument."""
    return Task(
        name=name,
        period=0.01,
        priority=1,
        partition="PARTITION0",
        wcet="100us",
        runnables=list(runnables),
        coexistence=coexistence,
    )


def findings_after(
    tmp_path: Path, edit: Callable[[Path], None], prepare: Callable[[Path], None] | None = None
) -> list[str]:
    """The cross-layer rule ids a copy of the safety fixture mints after *prepare*, then *edit*."""
    root = tmp_path / "model"
    shutil.copytree(SAFETY_MODEL_ROOT, root)
    if prepare is not None:
        prepare(root)
    edit(root)
    return [record.rule for record in check_cross_layer_consistency(str(root)).records]


@pytest.fixture(scope="module")
def hardware() -> tuple[Hardware, ...]:
    """The baseline the guard reads: one processor, one core, one memory.

    The demo model's values, stated here: the claim is that two pieces of code
    agree, not about one project's numbers. The processor carries no budget.
    Both budgeted elements declare ``asil_capability: B``, the middle of the
    order, so a raise, a clear and a lowering are all within reach.
    """
    return (
        Processor(name="CPU", kind="processor"),
        Core(name="CORE0", kind="core", threshold=0.7, enforcement="strict", asil_capability="B"),
        Memory(
            name="RAM0",
            kind="memory",
            type="RAM",
            size=262144,
            accessible=["CORE0"],
            threshold=0.8,
            enforcement="strict",
            asil_capability="B",
        ),
    )


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A real project on disk, with ``CORE1`` declared beside ``CORE0``.

    The admission tests need the delta ``editing/delta.py`` really produces: a
    hand-built entry cannot check its own shape.
    """
    return fixtures.build_fixture(tmp_path / "project", ACCESSIBLE_VECTOR)


def satisfies_at(
    component: str, site: tuple[str, str] | None, edit: Callable[[list[str]], list[str]]
) -> Callable[[Path], None]:
    """Rewrite one ``satisfies`` list of a safety-fixture component: its own, or a port's or a runnable's.

    *site* is ``None`` for the component's own list, else ``("ports", name)`` or
    ``("runnables", name)``; *edit* maps the list as it stands to the list written.
    """

    def apply(root: Path) -> None:
        path = root / "swc" / "safety" / f"{component}.yaml"
        held = read_yaml(path)
        if site is None:
            owner = held
        else:
            owner = next(member for member in held[site[0]] if member["name"] == site[1])
        owner["satisfies"] = edit(list(owner.get("satisfies", [])))
        if not owner["satisfies"]:
            del owner["satisfies"]
        write_yaml(path, held)

    return apply


def edit_requirement(requirement: str, **fields: Any) -> Callable[[Path], None]:
    """Set *fields* on one requirement file of the safety fixture; a ``None`` value drops the key."""

    def apply(root: Path) -> None:
        path = root / "requirements" / f"{requirement}.yaml"
        held = read_yaml(path)
        for field, value in fields.items():
            if value is None:
                held.pop(field, None)
            else:
                held[field] = value
        write_yaml(path, held)

    return apply


#: ``SpeedSensor`` declares no level and derives ``B`` from ``REQ-SAFETY-002``
#: alone, which makes it the component on which moving that one link moves the
#: maximum: the fixture's other bearer of the id, ``PlainWorker``, declares ``B``.
SPEED_LINK = "REQ-SAFETY-002@1"


#: The two member sites a ``satisfies`` list can sit on below the component.
MEMBER_SITES = [("ports", "pSafety"), ("runnables", "SampleSpeed")]


def moved_to(site: tuple[str, str]) -> Callable[[Path], None]:
    """``SpeedSensor``'s link moved from the component to *site*, before the baseline."""
    return combined_edits(
        satisfies_at("SpeedSensor", None, lambda held: [link for link in held if link != SPEED_LINK]),
        satisfies_at("SpeedSensor", site, lambda held: [*held, SPEED_LINK]),
    )


def outcome_delta(
    tmp_path: Path,
    source: Path,
    edit: Callable[[Path], None],
    *,
    prepare: Callable[[Path], None] | None = None,
) -> tuple[list[DeltaEntry], ModelSnapshot, ModelSnapshot]:
    """:func:`delta_over`, plus the staged snapshot: what the engine holds at step 5.

    *prepare* runs before the baseline snapshot, to give a case a baseline shape
    the committed fixture does not carry.
    """
    root = tmp_path / "model"
    shutil.copytree(source, root)
    if prepare is not None:
        prepare(root)
    baseline = load_snapshot(str(root))
    edit(root)
    staged = load_snapshot(str(root))
    return project_delta(diff_snapshots(baseline, staged), baseline=baseline, staged=staged), baseline, staged


def prepared_rules(tmp_path: Path, prepare: Callable[[Path], None]) -> list[str]:
    """The safety rules the prepared baseline mints, over a copy of its own."""
    root = tmp_path / "prepared"
    shutil.copytree(SAFETY_MODEL_ROOT, root)
    prepare(root)
    return safety_rules(root)


def safety_rules(model_root: Path) -> list[str]:
    """Every ``safety.*`` rule the two safety checks mint over *model_root*."""
    return [
        record.rule
        for record in check_cross_layer_consistency(str(model_root)).records
        if record.rule.startswith("safety.")
    ]


def rename_component(old: str, new: str) -> Callable[[Path], None]:
    """The shipped rename shape over the safety fixture: a ``remove``, a ``create``, every referrer.

    The protocol has no ``rename`` operation
    (``examples/rename-swc-via-remove-create-and-reference-updates.json``).
    """

    def edit(root: Path) -> None:
        document = read_yaml(root / "swc" / "safety" / f"{old}.yaml")
        document["name"] = new
        write_yaml(root / "swc" / "safety" / f"{new}.yaml", document)
        (root / "swc" / "safety" / f"{old}.yaml").unlink()
        for task in sorted((root / "tasks").glob("*.yaml"), key=lambda path: path.as_posix()):
            held = read_yaml(task)
            for reference in held.get("runnables", []):
                if reference["swc"] == old:
                    reference["swc"] = new
            write_yaml(task, held)
        composition = root / "compositions" / "Root.yaml"
        held = read_yaml(composition)
        for member in held["members"]:
            if member["type"] == old:
                member["name"] = member["type"] = new
        write_yaml(composition, held)

    return edit


def join_task(task: str, component: str, runnable: str) -> Callable[[Path], None]:
    """Schedule one more runnable in one task."""

    def edit(root: Path) -> None:
        path = root / "tasks" / f"{task}.yaml"
        document = read_yaml(path)
        document["runnables"].append({"swc": component, "runnable": runnable})
        write_yaml(path, document)

    return edit


def combined_edits(*edits: Callable[[Path], None]) -> Callable[[Path], None]:
    """One change set carrying every one of *edits*."""

    def edit(root: Path) -> None:
        for one in edits:
            one(root)

    return edit


#: The safety fixture's partition argument, on ``P_Argued``.
PARTITION_ARGUED_TEXT = (
    "The partition's components are placed in separate memory regions under memory protection; the argument "
    "is recorded in the item's safety case."
)


def renames_of(delta: Iterable[DeltaEntry]) -> dict[tuple[Any, ...], str]:
    """The rename pairs :func:`_detect_renames` reads out of *delta*, staged name to baseline name.

    The rename is the guard's only exemption, so it is asserted directly, not
    only through a silence.
    """
    from swcraft_tools.editing.safety_guard import _detect_renames

    return dict(_detect_renames(list(delta)).backward)


def fixture_verdict_rows(
    tmp_path: Path,
    edit: Callable[[Path], None],
    *,
    prepare: Callable[[Path], None] | None = None,
) -> tuple[tuple[str, str, Any, Any], ...]:
    """The shipped verdict over the safety fixture, as ``(kind, resource, old, new)`` rows.

    *prepare* is :func:`outcome_delta`'s.
    """
    delta, baseline, staged = outcome_delta(tmp_path, SAFETY_MODEL_ROOT, edit, prepare=prepare)
    return tuple(
        (change.kind.value, change.resource, change.field, change.old, change.new)
        for change in safety_verdict(delta, baseline, staged=staged).changes
    )


#: A project that has adopted ASIL and reports nothing, so a change set can be
#: measured committing (pass D refuses every change set on the safety fixture,
#: which carries findings on purpose). It carries two rated elements and one
#: unrated across two interfaces; a component with a declared ASIL and one with
#: a derived one; a ``require`` port whose measure answers a finding and one
#: written ahead of need; and a task of one level.
CLEAN_PROJECT: dict[str, Any] = {
    "swcraft.yaml": {
        "name": "clean",
        "model_root": "model",
        "dist_root": "dist",
        "views_root": "views",
        "arxml_version": "4.2.2",
    },
    "model/data_types/base/uint8_base.yaml": {
        "name": "uint8_base",
        "kind": "base_type",
        "size": 8,
        "encoding": "NONE",
        "native_declaration": "uint8",
    },
    "model/data_types/implementation/uint8.yaml": {"name": "uint8", "kind": "value_type", "base": "uint8_base"},
    "model/hardware/CPU.yaml": {"name": "CPU", "kind": "processor", "description": "The one processor."},
    "model/hardware/CORE0.yaml": {
        "name": "CORE0",
        "kind": "core",
        "threshold": 0.7,
        "enforcement": "strict",
        "description": "The one core.",
    },
    "model/hardware/PARTITION0.yaml": {
        "name": "PARTITION0",
        "kind": "partition",
        "core": "CORE0",
        "description": "The one partition.",
    },
    "model/interfaces/ISig.yaml": {
        "name": "ISig",
        "kind": "sender_receiver",
        "description": "One high element, one low, one unrated.",
        "data_elements": [
            {"name": "hi", "implementation_type": "uint8", "asil": "D"},
            {"name": "lo", "implementation_type": "uint8", "asil": "A"},
            {"name": "plain", "implementation_type": "uint8"},
        ],
    },
    "model/interfaces/ISig2.yaml": {
        "name": "ISig2",
        "kind": "sender_receiver",
        "description": "One unrated element only.",
        "data_elements": [{"name": "plain", "implementation_type": "uint8"}],
    },
    "model/requirements/REQ-1.yaml": {
        "id": "REQ-1",
        "title": "The levelled requirement",
        "description": "Allocates ASIL D to the three consuming components.",
        "req_type": "req",
        "version": 1,
        "source": "architecture",
        "asil": "D",
    },
    "model/requirements/REQ-2.yaml": {
        "id": "REQ-2",
        "title": "The unlevelled requirement",
        "description": "Allocates no level; it exists so Aux1 is linked.",
        "req_type": "req",
        "version": 1,
        "source": "architecture",
    },
    "model/swc/app/Prod.yaml": {
        "name": "Prod",
        "type": "application",
        "description": "Produces at ASIL D.",
        "asil": "D",
        "ports": [{"name": "pSig", "direction": "provide", "interface": "ISig"}],
        "runnables": [{"name": "Produce", "events": [{"type": "timing", "period": 0.01}]}],
        "handle_termination_and_restart": "no_support",
        "satisfies": ["REQ-1@1"],
    },
    "model/swc/app/Cons.yaml": {
        "name": "Cons",
        "type": "application",
        "description": "Consumes the low element under a declared measure.",
        "asil": "D",
        "ports": [
            {
                "name": "rSig",
                "direction": "require",
                "interface": "ISig",
                "measures": {"lo": "End-to-end protection profile 4."},
            }
        ],
        "runnables": [{"name": "Consume", "events": [{"type": "timing", "period": 0.01}]}],
        "handle_termination_and_restart": "no_support",
        "satisfies": ["REQ-1@1"],
    },
    "model/swc/app/Cons2.yaml": {
        "name": "Cons2",
        "type": "application",
        "description": "Carries a measure written ahead of need on an unrated element.",
        "asil": "D",
        "ports": [
            {
                "name": "rSig2",
                "direction": "require",
                "interface": "ISig2",
                "measures": {"plain": "A watchdog on the plain channel."},
            }
        ],
        "runnables": [{"name": "Consume2", "events": [{"type": "timing", "period": 0.01}]}],
        "handle_termination_and_restart": "no_support",
        "satisfies": ["REQ-1@1"],
    },
    "model/swc/app/Aux1.yaml": {
        "name": "Aux1",
        "type": "application",
        "description": "A component with no ports, declaring ASIL D.",
        "asil": "D",
        "runnables": [{"name": "AuxWork", "events": [{"type": "timing", "period": 0.02}]}],
        "handle_termination_and_restart": "no_support",
        "satisfies": ["REQ-2@1"],
    },
    "model/tasks/T.yaml": {
        "name": "T",
        "period": 0.01,
        "priority": 1,
        "partition": "PARTITION0",
        "wcet": "100us",
        "description": "One task, three runnables, one level.",
        "runnables": [
            {"swc": "Prod", "runnable": "Produce"},
            {"swc": "Cons", "runnable": "Consume"},
            {"swc": "Cons2", "runnable": "Consume2"},
        ],
    },
    "model/compositions/Root.yaml": {
        "name": "Root",
        "title": "Root",
        "root": True,
        "description": "The root composition.",
        "members": [{"name": name, "type": name} for name in ("Prod", "Cons", "Cons2", "Aux1")],
    },
}


def clean_project(root: Path, prepare: Callable[[Path], None] | None = None) -> Path:
    """:data:`CLEAN_PROJECT` on disk at *root*, optionally edited before the baseline."""
    for relative, document in CLEAN_PROJECT.items():
        write_yaml(root / relative, document)
    if prepare is not None:
        prepare(root / "model")
    return root


def through_the_engine(
    project: Path, operations: list[dict[str, Any]]
) -> tuple[dict[str, Any], list[list[tuple[str, str, str, Any, Any]]], list[tuple[str, ...]]]:
    """Stage *operations* against *project* as it stands on disk, answering both questions yes.

    Returns the response, the safety changes the host was shown at each review
    call in rendered order, and each call's change-set-level notes.
    """
    from swcraft_tools.editing.engine import HostChannel, handle_request

    questions: list[list[tuple[str, str, str, Any, Any]]] = []
    notes: list[tuple[str, ...]] = []

    def review(proposal: Any) -> ApprovalDecision:
        questions.append(
            [
                (change.kind.value, change.resource, change.field, change.old, change.new)
                for change in proposal.safety.changes
            ]
        )
        notes.append(tuple(proposal.safety.notes))
        return ApprovalDecision(
            change_set_id=proposal.change_set_id, baseline=proposal.baseline, approved=True, safety_approved=True
        )

    token = handle_request({"operation": "discover"}, project=str(project))["baseline"]
    response = handle_request(
        {"operation": "change_set", "baseline": token, "intent": "measured", "operations": operations},
        project=str(project),
        host=HostChannel(review=review),
    )
    return response, questions, notes


def committed_with(
    root: Path, operations: list[dict[str, Any]], prepare: Callable[[Path], None] | None = None
) -> tuple[str | None, list[tuple[str, str, str, Any, Any]]]:
    """Stage *operations* through ``handle_request`` and answer both questions yes.

    Returns the status and the safety changes the host was shown, in rendered
    order; ``("committed", [])`` is a change set nobody was asked about.
    """
    status, shown, _ = committed_with_notes(root, operations, prepare)
    return status, shown


def committed_with_notes(
    root: Path, operations: list[dict[str, Any]], prepare: Callable[[Path], None] | None = None
) -> tuple[str | None, list[tuple[str, str, str, Any, Any]], tuple[str, ...]]:
    """:func:`committed_with`, and the last review call's change-set-level notes beside it."""
    clean_project(root, prepare)
    assert list(check_cross_layer_consistency(str(root / "model")).records) == [], (
        "the baseline must report nothing, or pass D would refuse the change set before the guard is reached"
    )
    response, questions, notes = through_the_engine(root, operations)
    return response.get("status"), (questions[-1] if questions else []), (notes[-1] if notes else ())


def drop_component(name: str) -> list[dict[str, Any]]:
    """The operations that remove the component *name* and its root-composition member."""
    return [
        {"operation": "remove", "address": {"layer": "swc", "element": name}},
        {
            "operation": "remove",
            "address": {"layer": "compositions", "element": "Root", "path": [{"field": "members"}, {"member": name}]},
        },
    ]


#: The shared body of the twins :class:`TestAnAmbiguousRenamePairingAsks` renames, links
#: included: identical apart from the `name` that `_identity_stripped` removes.
RENAME_TWIN_BODY = {
    "type": "application",
    "description": "An identical twin.",
    "runnables": [{"name": "Run", "events": [{"type": "timing", "period": 0.05}]}],
    "handle_termination_and_restart": "no_support",
    "satisfies": ["RA@1", "RB@1"],
}


def twin_rename_pairs(model: Path) -> None:
    """Write the twins ``A`` and ``B`` and the requirements ``RA`` (D) and ``RB`` (B) they both satisfy."""
    for name, requirement, level in (("A", "RA", "D"), ("B", "RB", "B")):
        write_yaml(model / "swc" / "app" / f"{name}.yaml", {"name": name, **RENAME_TWIN_BODY})
        write_yaml(
            model / "requirements" / f"{requirement}.yaml",
            {
                "id": requirement,
                "title": f"{requirement} allocates ASIL {level}",
                "description": "Both twins satisfy this requirement.",
                "req_type": "req",
                "version": 1,
                "source": "architecture",
                "asil": level,
            },
        )
        composition = read_yaml(model / "compositions" / "Root.yaml")
        composition["members"].append({"name": name, "type": name})
        write_yaml(model / "compositions" / "Root.yaml", composition)


def crosswise_rename_pairs() -> list[dict[str, Any]]:
    """``A``/``B`` out, ``C``/``D`` in, with the two requirements' levels swapped."""
    operations: list[dict[str, Any]] = [
        {"operation": "remove", "address": {"layer": "swc", "element": "A"}},
        {"operation": "remove", "address": {"layer": "swc", "element": "B"}},
    ]
    for name in ("C", "D"):
        operations.append(
            {
                "operation": "create",
                "address": {"layer": "swc", "element": name},
                "value": {"name": name, "group": "app", **RENAME_TWIN_BODY},
            }
        )
    # `RA` drops to B and `RB` rises to D: the maximum each twin derives stays D.
    for requirement, level in (("RA", "B"), ("RB", "D")):
        operations.append(
            {
                "operation": "update",
                "address": {"layer": "requirements", "element": requirement, "path": [{"field": "asil"}]},
                "value": level,
            }
        )
    for name in ("A", "B"):
        operations.append(
            {
                "operation": "remove",
                "address": {
                    "layer": "compositions",
                    "element": "Root",
                    "path": [{"field": "members"}, {"member": name}],
                },
            }
        )
    for name in ("C", "D"):
        operations.append(
            {
                "operation": "create",
                "address": {
                    "layer": "compositions",
                    "element": "Root",
                    "path": [{"field": "members"}, {"member": name}],
                },
                "value": {"name": name, "type": name},
            }
        )
    return operations
