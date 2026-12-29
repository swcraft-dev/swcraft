"""Synthetic models for the links, the trace page and Apply: one builder, no hand-kept files.

Every fixture is a tiny model root written by Python into a test's ``tmp_path``,
every write naming ``encoding=`` and ``newline=``, as ``test_platform_io.py`` requires of
every text write in a test helper. Every model is synthetic: no element, file, document
or requirement of a real project, generic names only.

:class:`TraceModel` collects element documents and writes them; :func:`write_project`
wraps a project around it. Apply's tests share :class:`ApplyProject`, :func:`tree`
and :func:`failing_replace`, so no test module imports another. :func:`person_approval` and
:func:`approvals_file` are the one builder of an approval and of an approvals file, for these
tests and ``link_store_support``'s.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml
from model_files import model_element_storage_name
from pydantic import TypeAdapter
from swcraft_tools.model_registry import current_registry
from swcraft_tools.model_state import load_model_state, scan_layer
from swcraft_tools.project import SwcraftProject, require_project
from swcraft_tools.requirement_links import (
    APPROVALS_SUFFIX,
    ApprovalsFile,
    approvals_bytes,
    document_stem,
    link_fingerprint,
    store_file_name,
    update_store_file,
)
from swcraft_tools.schema import Requirement
from swcraft_tools.trace import LINKABLE_LABELS
from swcraft_tools.trace_address import TargetAddress
from swcraft_tools.trace_apply import ApplyPlan, ApplyRun, plan_links_apply, run_links_apply
from swcraft_tools.writer.elements import element_to_dict
from swcraft_tools.yaml_load import load_yaml_document

#: The implementation type every data element of a fixture carries.
DATA_TYPE = "uint8"


def _write(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(document, default_flow_style=False, sort_keys=False), encoding="utf-8", newline="\n")


def port(
    name: str,
    *,
    direction: str = "provide",
    interface: str | None = None,
    description: str = "",
    satisfies: Iterable[str] = (),
) -> dict[str, Any]:
    """A port document; ``interface=None`` writes a port with no interface."""
    document: dict[str, Any] = {"name": name, "direction": direction}
    if interface is not None:
        document["interface"] = interface
    if description:
        document["description"] = description
    if satisfies:
        document["satisfies"] = list(satisfies)
    return document


def runnable(
    name: str,
    *,
    description: str = "",
    reads: Iterable[tuple[str, str]] = (),
    writes: Iterable[tuple[str, str]] = (),
    calls: Iterable[tuple[str, str]] = (),
    satisfies: Iterable[str] = (),
) -> dict[str, Any]:
    """A runnable document; *reads* and *writes* are ``(port, element)``, *calls* ``(port, operation)``."""
    document: dict[str, Any] = {"name": name}
    if description:
        document["description"] = description
    if reads:
        document["reads"] = [{"port": p, "element": e} for p, e in reads]
    if writes:
        document["writes"] = [{"port": p, "element": e} for p, e in writes]
    if calls:
        document["calls"] = [{"port": p, "operation": o} for p, o in calls]
    if satisfies:
        document["satisfies"] = list(satisfies)
    return document


class TraceModel:
    """A model root under construction: element documents keyed by their path below the root."""

    def __init__(self) -> None:
        self.files: dict[str, dict[str, Any]] = {}
        # The one data type every data element is typed with, so an interface loads and draws no finding.
        self.put(
            model_element_storage_name("uint8_base", kind="base_type"),
            {"name": "uint8_base", "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8_t"},
        )
        self.put(
            model_element_storage_name(DATA_TYPE, kind="value_type"),
            {"name": DATA_TYPE, "kind": "value_type", "base": "uint8_base"},
        )

    # -- the files ---------------------------------------------------------

    def put(self, relative: str, document: dict[str, Any]) -> None:
        self.files[relative] = document

    def get(self, relative: str) -> dict[str, Any]:
        return self.files[relative]

    # -- requirements ------------------------------------------------------

    def requirement(
        self,
        identifier: str,
        title: str,
        description: str = "",
        *,
        version: int = 1,
        document: str | None = None,
        stub: bool = False,
        source: str = "external",
        derived_from: Iterable[str] = (),
        relative: str | None = None,
    ) -> None:
        """A requirement document, stored under its plain name unless *relative* names another file."""
        payload: dict[str, Any] = {
            "id": identifier,
            "title": title,
            "description": description,
            "version": version,
            "source": source,
        }
        if document is not None:
            payload["document"] = document
        if stub:
            payload["stub"] = True
        if derived_from:
            payload["derived_from"] = list(derived_from)
        self.put(relative or model_element_storage_name(identifier, layer="requirements"), payload)

    # -- components --------------------------------------------------------

    def component(
        self,
        name: str,
        *,
        description: str = "",
        ports: Sequence[dict[str, Any]] = (),
        runnables: Sequence[dict[str, Any]] = (),
        satisfies: Iterable[str] = (),
        external: bool = False,
        group: str = "app",
        asil: str | None = None,
    ) -> None:
        document: dict[str, Any] = {"name": name}
        if description:
            document["description"] = description
        if asil is not None:
            document["asil"] = asil
        if external:
            document["external"] = True
            document["external_ref"] = f"/Outside/{name}"
            document["external_dest"] = "APPLICATION-SW-COMPONENT-TYPE"
        if ports:
            document["ports"] = list(ports)
        if runnables:
            document["runnables"] = list(runnables)
        if satisfies:
            document["satisfies"] = list(satisfies)
        self.put(f"swc/{group}/{name}.yaml", document)

    def link(self, relative: str, *links: str) -> None:
        """Append *links* to the ``satisfies`` of the element stored at *relative*."""
        self.get(relative).setdefault("satisfies", []).extend(links)

    # -- interfaces --------------------------------------------------------

    def sr_interface(
        self,
        name: str,
        elements: Sequence[tuple[str, str]],
        *,
        description: str = "",
        satisfies: Iterable[str] = (),
    ) -> None:
        """A sender-receiver interface; *elements* are ``(name, description)``."""
        document: dict[str, Any] = {
            "name": name,
            "kind": "sender_receiver",
            "data_elements": [
                {"name": element, "implementation_type": DATA_TYPE, **({"description": text} if text else {})}
                for element, text in elements
            ],
        }
        if description:
            document["description"] = description
        if satisfies:
            document["satisfies"] = list(satisfies)
        self.put(f"interfaces/{name}.yaml", document)

    def cs_interface(
        self,
        name: str,
        operations: Sequence[tuple[str, str]],
        *,
        description: str = "",
        satisfies: Iterable[str] = (),
    ) -> None:
        """A client-server interface; *operations* are ``(name, description)``."""
        document: dict[str, Any] = {
            "name": name,
            "kind": "client_server",
            "operations": [{"name": op, **({"description": text} if text else {})} for op, text in operations],
        }
        if description:
            document["description"] = description
        if satisfies:
            document["satisfies"] = list(satisfies)
        self.put(f"interfaces/{name}.yaml", document)

    def external_interface(
        self, name: str, *, data_elements: Sequence[str] = (), operations: Sequence[str] = ()
    ) -> None:
        document: dict[str, Any] = {"name": name, "kind": "external_interface", "external_ref": f"/Outside/{name}"}
        if data_elements:
            document["external_dest"] = "SENDER-RECEIVER-INTERFACE"
            document["data_elements"] = list(data_elements)
        if operations:
            document["external_dest"] = "CLIENT-SERVER-INTERFACE"
            document["operations"] = list(operations)
        self.put(f"interfaces/{name}.yaml", document)

    # -- compositions, tasks, hardware -------------------------------------

    def composition(self, name: str, *, description: str = "", satisfies: Iterable[str] = ()) -> None:
        document: dict[str, Any] = {"name": name, "title": name}
        if description:
            document["description"] = description
        if satisfies:
            document["satisfies"] = list(satisfies)
        self.put(f"compositions/{name}.yaml", document)

    def task(self, name: str, *, partition: str, description: str = "", satisfies: Iterable[str] = ()) -> None:
        document: dict[str, Any] = {"name": name, "period": 0.01, "priority": 10, "partition": partition}
        if description:
            document["description"] = description
        if satisfies:
            document["satisfies"] = list(satisfies)
        self.put(f"tasks/{name}.yaml", document)

    def hardware(
        self, name: str, kind: str, *, description: str = "", satisfies: Iterable[str] = (), **keys: Any
    ) -> None:
        """A hardware element of *kind*; the keys its kind requires default to a minimal valid value."""
        required: dict[str, dict[str, Any]] = {
            "processor": {},
            "core": {"threshold": 0.8},
            "partition": {"core": "Core0"},
            "memory": {"type": "RAM", "size": 1024, "accessible": ["Core0"], "threshold": 0.8},
        }
        document: dict[str, Any] = {"name": name, "kind": kind, **required[kind], **keys}
        if description:
            document["description"] = description
        if satisfies:
            document["satisfies"] = list(satisfies)
        self.put(f"hardware/{name}.yaml", document)

    # -- writing -----------------------------------------------------------

    def write(self, model_root: Path) -> Path:
        for relative, document in self.files.items():
            _write(model_root / relative, document)
        model_root.mkdir(parents=True, exist_ok=True)
        return model_root


def write_project(model: TraceModel, project_dir: Path) -> Path:
    """Write *model* as a project under *project_dir*; return its manifest."""
    model.write(project_dir / "model")
    manifest = project_dir / "swcraft.yaml"
    _write(
        manifest,
        {
            "name": "trace-project",
            "schema_version": "1.0",
            "model_root": "model",
            "dist_root": "dist",
            "views_root": "views",
            "outputs": {"arxml": "dist/model.arxml", "needs": "dist/needs.json"},
        },
    )
    return manifest


#: A small vocabulary the scale model's texts are drawn from, deterministically.
_SCALE_WORDS = (
    "brake wheel speed pressure door lock lamp light fault diagnostic sensor actuator torque motor "
    "battery charge voltage current temperature cooling fan window seat mirror horn wiper steering "
    "angle yaw rate gateway frame signal command state request release monitor limit threshold"
).split()


#: The document :func:`scale_model`'s first *large_document* requirements belong to.
LARGE_DOCUMENT = "Large Spec"


def scale_model(
    *, requirements: int = 6000, components: int = 150, documents: int = 20, large_document: int = 0
) -> TraceModel:
    """The benchmark's synthetic model, deterministic.

    *components* components of 10 ports and 3 runnables each, and *requirements* requirements, a third of them
    linked: the first *large_document* in :data:`LARGE_DOCUMENT`, the rest over *documents* documents."""
    model = TraceModel()
    words = _SCALE_WORDS
    for index in range(components):
        a, b, c = words[index % len(words)], words[(index * 7 + 3) % len(words)], words[(index * 13 + 5) % len(words)]
        interface = f"IScale{index}"
        model.sr_interface(interface, [(f"{a}Value", f"the {a} {b} value")])
        model.component(
            f"Unit{index}",
            description=f"{a} {b} {c} unit",
            ports=[
                port(f"p{a.capitalize()}{b.capitalize()}{slot}", interface=interface, description=f"{b} {c} port")
                for slot in range(10)
            ],
            runnables=[runnable(f"Run{c.capitalize()}{slot}", description=f"{c} {a} step") for slot in range(3)],
        )
    for index in range(requirements):
        a, b, c = words[index % len(words)], words[(index * 5 + 1) % len(words)], words[(index * 11 + 2) % len(words)]
        identifier = f"REQ-{index:05d}"
        model.requirement(
            identifier,
            f"{a.capitalize()} {b}",
            f"The {a} {b} shall control the {c}.",
            document=LARGE_DOCUMENT if index < large_document else f"Spec {index % documents}",
        )
        if index % 3 == 0:
            model.link(f"swc/app/Unit{index % components}.yaml", f"{identifier}@1")
    return model


# ---------------------------------------------------------------------------
# The working cycle
# ---------------------------------------------------------------------------

#: The cycle's two documents.
CYCLE_DOCUMENTS = ("Plant Spec", "Platform Spec")

#: The cycle's requirements as the interchange file brings them: ``(id, title, content, document)``.
CYCLE_REQUIREMENTS: tuple[tuple[str, str, str, str], ...] = (
    ("PL-1", "Pump flow", "The Pump shall deliver the coolant flow.", "Plant Spec"),
    ("PL-2", "Pump reset", "The pump service shall reset a stored fault on request.", "Plant Spec"),
    ("PL-3", "Valve limit", "The Valve shall limit the coolant flow to 600 l/h.", "Plant Spec"),
    ("PL-4", "Plant grouping", "The Plant composition shall group the coolant units.", "Plant Spec"),
    ("PL-5", "Flow signal", "The flow signal shall carry the coolant flow in l/h.", "Plant Spec"),
    ("PF-1", "Valve input", "The Valve shall read the coolant flow input.", "Platform Spec"),
    ("PF-2", "Cyclic task", "The cyclic task shall run every 10 ms.", "Platform Spec"),
    ("PF-3", "Memory budget", "The Ram usage shall stay bounded.", "Platform Spec"),
    ("PF-4", "Core load", "The Core0 load shall stay below its threshold.", "Platform Spec"),
    ("PF-5", "Controller", "The Mcu shall host the application partition.", "Platform Spec"),
)


def cycle_need(identifier: str, **fields: Any) -> dict[str, Any]:
    """The interchange need of the cycle's requirement *identifier*, *fields* replacing its keys."""
    (title, content, document) = next(row[1:] for row in CYCLE_REQUIREMENTS if row[0] == identifier)
    return {"id": identifier, "title": title, "content": content, "type": "req", "document": document, **fields}


def cycle_needs(*needs: dict[str, Any], baseline: str = "Baseline-1") -> dict[str, Any]:
    """An interchange document whose one version, *baseline*, holds *needs* and is current."""
    return {"current_version": baseline, "versions": {baseline: {"needs": {need["id"]: need for need in needs}}}}


def cycle_model() -> TraceModel:
    """The working cycle's model: every kind of target, and a link on each document to start from.

    No requirement is in it: the cycle starts with the requirements import of
    :data:`CYCLE_REQUIREMENTS`, which writes them at version 1. ``PL-1`` (on
    ``Pump``), ``PF-1`` (on port ``pFlowIn`` of ``Valve``) and ``PF-2`` (on
    ``Task10ms``) are linked, so each document has a neighbour. Generic names only.
    """
    model = TraceModel()
    model.sr_interface("IFlow", [("flow", "the coolant flow in l/h")], description="the coolant flow signal")
    model.cs_interface("IService", [("reset", "reset a stored fault")], description="the pump service")
    model.component(
        "Pump",
        description="delivers the coolant flow",
        ports=[
            port("pFlow", interface="IFlow", description="the delivered coolant flow"),
            port("pService", interface="IService", description="the pump service"),
        ],
        runnables=[runnable("Run_Pump", description="pump drive step", writes=[("pFlow", "flow")])],
        satisfies=["PL-1@1"],
    )
    model.component(
        "Valve",
        description="limits the coolant flow",
        ports=[
            port(
                "pFlowIn",
                direction="require",
                interface="IFlow",
                description="the coolant flow input",
                satisfies=["PF-1@1"],
            )
        ],
        runnables=[runnable("Run_Valve", description="valve limit step", reads=[("pFlowIn", "flow")])],
    )
    for name in ("Pump", "Valve"):  # what the ARXML writer requires of a component it writes
        model.get(f"swc/app/{name}.yaml")["handle_termination_and_restart"] = "no_support"
    model.composition("Plant", description="the plant composition of the coolant units")
    model.hardware("Mcu", "processor", description="the controller")
    model.hardware("Core0", "core", description="the application core")
    model.hardware("AppPart", "partition", description="the application partition")
    model.hardware("Ram", "memory", description="the main memory")
    model.task("Task10ms", partition="AppPart", description="the cyclic task", satisfies=["PF-2@1"])
    return model


# ---------------------------------------------------------------------------
# Every link state: the trace page's and needs.json's shared fixture
# ---------------------------------------------------------------------------


def every_link_state() -> TraceModel:
    """A model holding every state a link can be in, every reason, and every kind of holder.

    Requirements: ``R-OK``, ``R-STALE`` and ``R-MIXED`` at version 2, ``R-BARE``, ``R-BAD`` and ``R-NONE`` at
    version 1, ``R-DUP`` declared by two files, ``R-STUB`` a stub and ``R-DOC`` naming no document; ``R-MISSING`` is
    declared nowhere. ``A-1``, an architecture requirement, derives from a confirmed, a stale, a stub and an
    undeclared requirement and from a held and an unheld element. The links: ``Ctl``'s own list, its port ``pOut``
    and its runnable ``Step``; ``Other``'s port ``pIn`` and runnable ``Run``; an interface, a composition holding
    only an element-form member, a task and a core. Generic names only; every model is synthetic.
    """
    model = TraceModel()
    model.requirement("R-OK", "Confirmed", "linked at its version", version=2, document="Spec A")
    model.requirement("R-STALE", "Stale", "linked at an older version", version=2, document="Spec A")
    model.requirement("R-MIXED", "Mixed", "one holder names it twice", version=2, document="Spec A")
    model.requirement("R-BARE", "Bare", "linked without a version", document="Spec A")
    model.requirement("R-BAD", "Bad suffix", "linked with suffixes that are no versions", document="Spec B")
    model.requirement("R-NONE", "Unlinked", "no element names it", document="Spec B")
    model.requirement("R-DOC", "No document", "the requirement names no document")
    model.requirement("R-DUP", "Twice, first", "declared by two files", document="Spec B")
    model.requirement(
        "R-DUP", "Twice, second", "declared by two files", document="Spec B", relative="requirements/R-DUP~1.yaml"
    )
    model.requirement("R-STUB", "Stub", "a placeholder", stub=True)
    model.requirement(
        "A-1",
        "Architecture",
        "derived from requirements and elements",
        source="architecture",
        derived_from=["R-OK@2", "R-STALE@1", "R-STUB@1", "R-MISSING@1", "hardware:Core0", "swc:Ghost"],
    )
    model.sr_interface("IFlow", [("flow", "the flow")], satisfies=["R-OK@2"])
    model.component(
        "Ctl",
        ports=[port("pOut", interface="IFlow", satisfies=["R-STALE@1", "R-STUB@1"])],
        runnables=[runnable("Step", satisfies=["R-BARE", "R-MIXED", "R-MIXED@2", "R-MIXED@1"])],
        satisfies=["R-OK@2", "R-MISSING@1"],
    )
    model.component(
        "Other",
        ports=[port("pIn", direction="require", interface="IFlow", satisfies=["R-DUP@1"])],
        runnables=[runnable("Run", satisfies=["R-BAD@x", "R-BAD@01"])],
    )
    model.composition("Top", satisfies=["swc:Ctl"])
    model.hardware("Mcu", "processor")
    model.hardware("Core0", "core", satisfies=["R-OK@2"])
    model.hardware("Part", "partition")
    model.task("Cyclic", partition="Part", satisfies=["R-OK@2"])
    return model


# ---------------------------------------------------------------------------
# Apply's projects: one model, its approvals file and the plan
# ---------------------------------------------------------------------------

CTL = TargetAddress("swc", None, "Ctl")
OUT = TargetAddress("port", "Ctl", "pOut")
STEP = TargetAddress("runnable", "Ctl", "Step")
TOP = TargetAddress("processor", None, "Top")


def apply_model() -> TraceModel:
    """SR-1 at version 2, linked to ``Ctl`` at version 1 (awaiting confirmation); SR-2 and SR-3 unlinked.

    ``Top`` is a processor: a top-level element a link may name, its file of the plainest shape.
    """
    model = TraceModel()
    model.requirement("SR-1", "Brake temperature", "Supervise the brake temperature", version=2)
    model.requirement("SR-2", "Door lock", "Doors shall lock")
    model.requirement("SR-3", "Lamp state", "The lamp state shall be reported")
    model.component(
        "Ctl",
        description="brake control",
        satisfies=["SR-1@1"],
        ports=[port("pOut")],
        runnables=[runnable("Step")],
    )
    model.hardware("Top", "processor", description="the top processor")
    return model


def _serialize(element: Any) -> str:
    """The text :func:`~swcraft_tools.writer.elements.write_element` writes for *element*."""
    return yaml.safe_dump(element_to_dict(element), default_flow_style=False, sort_keys=False)


def writer_form(model_root: Path) -> None:
    """Rewrite every linkable file in the writer's own form, so a test sees no *writer's form* entry by accident."""
    registry = current_registry()
    for layer in LINKABLE_LABELS:  # the linkable layers, named by the trace module, never listed here
        adapter = TypeAdapter(registry.layer(layer).element_annotation)
        for entry in scan_layer(model_root, layer, registry=registry).files:
            element = adapter.validate_python(load_yaml_document(entry.path.read_text(encoding="utf-8")))
            entry.path.write_text(_serialize(element), encoding="utf-8", newline="\n")


def person_approval(requirement: Requirement, target: dict[str, Any] | None, **marks: Any) -> dict[str, Any]:
    """A person's approval of *requirement*'s *target* at the version and link fingerprint it holds, with *marks*."""
    return {
        "requirement": requirement.id,
        "version": requirement.version,
        "fingerprint": link_fingerprint(requirement),
        "target": target,
        "proposedBy": "person",
        **marks,
    }


def approvals_file(document: str | None, approvals: list[Any]) -> ApprovalsFile:
    """The approvals file of *document* (``None``: the no-document group) holding *approvals*."""
    return ApprovalsFile.model_validate(
        {"kind": "requirement-link-approvals", "formatVersion": 1, "document": document, "approvals": approvals}
    )


class ApplyProject:
    """A synthetic project, its approvals file and the plan over them.

    The models here name no document, so the store holds one approvals file, the no-document group's (:attr:`file`).
    """

    def __init__(self, tmp_path: Path, model: TraceModel, *, in_writer_form: bool = True) -> None:
        self.dir = tmp_path / "project"
        self.manifest = write_project(model, self.dir)
        self.root = self.dir / "model"
        if in_writer_form:
            writer_form(self.root)
        self.file = store_file_name(document_stem(None), APPROVALS_SUFFIX)
        self.approvals = self.dir / self.file

    @property
    def project(self) -> SwcraftProject:
        return require_project(str(self.manifest))

    def approve(self, targets: Mapping[str, TargetAddress | None]) -> list[dict[str, Any]]:
        """A person's approval of each requirement's target, at the version and link fingerprint the model holds."""
        requirements = {requirement.id: requirement for requirement in load_model_state(self.root)["requirements"]}
        return [
            person_approval(requirements[identifier], None if target is None else target.to_json())
            for identifier, target in targets.items()
        ]

    def write(self, approvals: list[dict[str, Any]]) -> Path:
        """Write *approvals* as the approvals file through the store's own writer; return its path."""
        data = approvals_bytes(approvals_file(None, approvals))
        update_store_file(self.project, document_stem(None), APPROVALS_SUFFIX, lambda _current: (data, None))
        return self.approvals

    def plan(self, approvals: list[dict[str, Any]] | None = None) -> ApplyPlan:
        if approvals is not None:
            self.write(approvals)
        return plan_links_apply(self.project)

    def run(self, *, dry_run: bool = False, expect_plan: str | None = None, **keys: Any) -> ApplyRun:
        return run_links_apply(self.project, dry_run=dry_run, expect_plan=expect_plan, **keys)

    def edit(self, relative: str, change: Any) -> None:
        """Change the element file at *relative* below the model root through *change(document)*."""
        path = self.root / relative
        document = load_yaml_document(path.read_text(encoding="utf-8"))
        change(document)
        path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")


def tree(directory: Path) -> dict[str, bytes]:
    """Every file below *directory*, by its relative POSIX name: the bytes a refusal must leave alone."""
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in sorted(directory.rglob("*"), key=lambda path: path.as_posix())
        if path.is_file()
    }


def failing_replace(monkeypatch: pytest.MonkeyPatch, failing: int) -> list[Any]:
    """Make the *failing*-th ``os.replace`` raise; return the targets it was called with."""
    real_replace = os.replace
    calls: list[Any] = []

    def replace(src: Any, dst: Any) -> None:
        calls.append(dst)
        if len(calls) == failing:
            raise OSError("injected rename failure")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    return calls
