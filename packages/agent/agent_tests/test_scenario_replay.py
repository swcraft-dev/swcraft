"""Deterministic scenario replay tests.

Each test loads a real ``fixtures/scenarios/0N-*.yaml`` script, drives a ``SwcraftAgent``
with a ``FakeLLMClient`` scripted to issue the walkthrough's tool calls, and asserts the
resulting model state (no real Azure OpenAI calls). Traces use `discover` / `read` /
`change_set` plus `build`; a seeded baseline is committed through the editing engine, except in
the case that reads the baseline token from the audit log, which writes its seed by hand (no record).

**Every mutating turn is reviewed**: the server runs in ``SWCRAFT_REVIEW=elicit``, so a
change set is applied only after the turn's ``ScriptedApprover`` approved the exact staged
delta, and a weakening asks a second question. A client with no approver declares no
elicitation capability and the server abandons every change set. The answer counts are
pinned by ``test_scenario_files.py``.

- Scenarios 1–4 use the ``tmp_path`` scaffold.
- Scenario 5 is ``slow`` and uses a git worktree checkout; its build runs the direct
  ``swcraft_tools.cli validate`` command (``build_override_command``), so nothing is
  installed inside the worktree.
- Scenario 6 is the scoped run: a server per turn, a scope question and a safety question.
- Two replays carry out a change plan, unscoped and scoped; their scripts are written by the test.
"""

from __future__ import annotations

import json
import ntpath
import posixpath
import re
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from agent_fakes import FakeLLMClient
from engine_model import (
    commit,
    commit_on_scaffold,
    complete_component,
    create,
    element_of,
    float32_types,
    project_for,
    requirement,
    root_member,
    sender_receiver,
)
from fixed_uuids import fixed_uuid, module_minting_fixed_uuids
from model_builders import write_processor, write_root_composition
from model_files import element_path, layer_directories, write_yaml_file

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCENARIOS_DIR = Path(__file__).resolve().parent / "fixtures" / "scenarios"


def build_override_command(manifest: Path, interpreter: str = sys.executable) -> str:
    """Return scenario 5's ``SWCRAFT_MCP_BUILD_COMMAND`` override.

    The *direct* ``swcraft_tools.cli validate`` command, never a repo build wrapper: the
    worktree has no environment of its own. ``interpreter`` defaults to the suite's own,
    which is not on ``PATH`` under ``dev.py test-slow``. ``as_posix()`` keeps ``shlex.split()``
    from treating Windows backslashes as escapes.

    Raises:
        ValueError: if ``interpreter`` is not an absolute path.
    """
    executable = Path(interpreter)
    if not executable.is_absolute():
        raise ValueError(
            f"the build override needs an absolute interpreter path, got {interpreter!r}: "
            f"the worktree checkout has no environment of its own, and a bare name resolves "
            f"against PATH — which does not carry the checkout's .venv"
        )
    return f"{executable.as_posix()} -m swcraft_tools.cli validate --project {Path(manifest).as_posix()}"


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


#: An item's token, wherever an answer or a note names one.
_PLAN_ITEM = re.compile(r"pl-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}/[0-9]+")


class _ProtocolFake(FakeLLMClient):
    """``FakeLLMClient`` whose change sets learn their baseline and their plan item from earlier answers.

    A ``change_set`` whose ``baseline`` is the sentinel below gets the last ``discover``'s token, and one whose
    ``plan_item`` is the other sentinel the last token an answer named, from an earlier turn too.
    """

    BASELINE = "<from discover>"
    PLAN_ITEM = "<from the last answer>"

    def complete(self, messages, tools, tool_executor):
        baseline = {"value": ""}

        def execute(name, args):
            if name == "change_set" and args.get("baseline") == self.BASELINE:
                args = {**args, "baseline": baseline["value"]}
            if args.get("plan_item") == self.PLAN_ITEM:
                args = {**args, "plan_item": _PLAN_ITEM.findall("\n".join(self.results))[-1]}
            result = tool_executor(name, args)
            if name == "discover":
                baseline["value"] = json.loads(result)["baseline"]
            return result

        return super().complete(messages, tools, execute)


def change_set(intent: str, operations: list[dict]) -> tuple[str, dict]:
    """One ``change_set`` program round, against whatever ``discover`` last answered."""
    return ("change_set", {"baseline": _ProtocolFake.BASELINE, "intent": intent, "operations": operations})


def _review_client(manifest: Path):
    """A client that can answer the server's review elicitations.

    The approver is a placeholder (``run_script`` installs each turn's own); passing one
    makes the client declare the elicitation capability.
    """
    from swcraft_agent.approval import ScriptedApprover
    from swcraft_agent.core import REVIEW_ELICIT, review_server_env
    from swcraft_agent.mcp_client import SwcraftMcpClient

    return SwcraftMcpClient(str(manifest), env=review_server_env(review=REVIEW_ELICIT), approver=ScriptedApprover())


def _install_recording_approver(monkeypatch, model_root: str | None = None) -> list:
    """Record every per-turn approver ``run_script`` installs, in turn order.

    With a *model_root*, each also captures the model's fingerprint as its turn began, so one
    run can assert that a specific turn changed nothing.
    """
    import swcraft_agent.cli as _cli
    from swcraft_tools.session import model_fingerprint

    created: list = []
    base = _cli.ScriptedApprover

    class _RecordingApprover(base):  # type: ignore[valid-type, misc]
        def __init__(self, answers=None) -> None:
            super().__init__(answers)
            self.fingerprint_at_start = None if model_root is None else model_fingerprint(model_root)
            created.append(self)

    monkeypatch.setattr(_cli, "ScriptedApprover", _RecordingApprover)
    return created


def _replay(scenario_path: str, mcp_client, program: list, tmp_path: Path, monkeypatch):
    """Load scenario, build agent, run via run_script, return transcript."""
    from swcraft_agent.cli import run_script
    from swcraft_agent.core import SwcraftAgent

    prompt_file = tmp_path / "prompt.md"
    if not prompt_file.exists():
        prompt_file.write_text("You are a test assistant.", encoding="utf-8")
    monkeypatch.setenv("SWCRAFT_AGENT_SYSTEM_PROMPT", str(prompt_file))

    fake = _ProtocolFake(program)
    agent = SwcraftAgent(
        project_path=str(mcp_client._project_path),
        llm=fake,
        mcp=mcp_client,
    )
    turns = yaml.safe_load(Path(scenario_path).read_text(encoding="utf-8"))
    transcript = run_script(agent, scenario_path)
    return transcript, turns, fake


def _read(mcp, address: dict, form: str | None = None) -> object:
    """The ``read`` response's ``value``.

    A *layer* address answers a summary by default, which carries a collection as its count;
    pass ``form="full"`` to check what a collection contains.
    """
    arguments = {"address": address} | ({} if form is None else {"form": form})
    return json.loads(mcp.call_tool("read", arguments))["value"]


# ---------------------------------------------------------------------------
# Scenario 1: Add SWC with port and runnable
# ---------------------------------------------------------------------------


def _seed_scenario1(model_root: str) -> None:
    """The baseline scenario 1 starts from: the interface, and an untraced requirement, written by hand.

    ``REQ_ENG_001`` is seeded with nothing satisfying it (a ``validate`` warning, not a
    refusal); the SWC's own ``create`` payload carries the ``satisfies`` link the user names.
    The processor is seeded because a model without one fails staged validation. Written by hand
    for the replay whose audit records name a baseline token over the model's bytes: the engine
    writes the root composition's empty collections, so the same model would record another token.
    """
    write_processor(model_root)
    write_root_composition(model_root)
    for layer, identity, value in map(element_of, _scenario1_baseline()):
        write_yaml_file(element_path(model_root, layer, identity), value)


def _scenario1_baseline() -> list[dict[str, Any]]:
    """Return the ``create`` of each element scenario 1's baseline adds to the scaffold."""
    return [
        *float32_types(),
        sender_receiver("ISpeed", "speed", "float32"),
        requirement(
            "REQ_ENG_001",
            "Engine speed control shall be implemented",
            "The engine speed control function shall be provided by EngineController.",
        ),
    ]


def _component(name: str, group: str, ports: list[dict[str, str]], *satisfies: str) -> dict[str, Any]:
    """Return the ``create`` of a completed application component."""
    value = complete_component({"name": name, "group": group, "type": "application", "ports": ports, "runnables": []})
    if satisfies:
        value["satisfies"] = list(satisfies)
    return create("swc", name, value)


def _budgeted(component: dict[str, Any], ram0: int) -> dict[str, Any]:
    """*component*'s ``create`` with a ``RAM0`` budget of *ram0* bytes."""
    return {**component, "value": {**component["value"], "memory": {"RAM0": ram0}}}


def _seed_scenario1_through_the_engine(model_root: Path) -> None:
    """Commit scenario 1's baseline, as :func:`_seed_scenario1` writes it, through the engine."""
    commit_on_scaffold(model_root, *_scenario1_baseline())


#: Scenario 1's two turns, as its tool trace narrates.
def _scenario1_program() -> list:
    return [
        # Turn 1: the SWC with its provide port and its `satisfies` link, one operation.
        [
            ("discover", {}),
            change_set(
                "Add the application SWC EngineController with its provide port, traced to REQ_ENG_001",
                [
                    {
                        "operation": "create",
                        "address": {"layer": "swc", "element": "EngineController"},
                        "value": {
                            "name": "EngineController",
                            "group": "powertrain",
                            "type": "application",
                            "ports": [{"name": "pEngineSpeed", "direction": "provide", "interface": "ISpeed"}],
                            "handle_termination_and_restart": "no_support",
                            "satisfies": ["REQ_ENG_001@1"],
                        },
                    },
                ],
            ),
        ],
        "Added EngineController with provide port pEngineSpeed on ISpeed, traced to REQ_ENG_001.",
        # Turn 2: the runnable, addressed as a member of the SWC that now exists.
        [
            ("discover", {}),
            change_set(
                "Add the ComputeSpeed runnable with a 10 ms timing event",
                [
                    {
                        "operation": "create",
                        "address": {
                            "layer": "swc",
                            "element": "EngineController",
                            "path": [{"field": "runnables"}, {"member": "ComputeSpeed"}],
                        },
                        "value": {"name": "ComputeSpeed", "events": [{"type": "timing", "period": 0.01}]},
                    }
                ],
            ),
        ],
        "Added runnable ComputeSpeed with a 10ms timing event.",
    ]


def test_scenario1_add_swc_port_runnable(scaffolded_project, tmp_path, monkeypatch):
    """Scenario 1: two change sets, one review question each, both committed."""
    _seed_scenario1_through_the_engine(scaffolded_project.parent / "model")
    approvers = _install_recording_approver(monkeypatch)

    scenario_path = str(_SCENARIOS_DIR / "01-add-swc.yaml")

    with _review_client(scaffolded_project) as mcp:
        transcript, turns, fake = _replay(scenario_path, mcp, _scenario1_program(), tmp_path, monkeypatch)

        assert len(transcript) == len(turns) == 2
        assert [name for name, _ in fake.calls] == ["discover", "change_set", "discover", "change_set"]

        results = [json.loads(result) for result in fake.results]
        assert results[1]["status"] == "committed", results[1]
        assert results[3]["status"] == "committed", results[3]

        assert [approver.answers_given for approver in approvers] == [["y"], ["y"]]
        assert "pEngineSpeed" in approvers[0].prompts[0]
        assert "ComputeSpeed" in approvers[1].prompts[0]
        assert "The exact delta (1 entry)" in approvers[0].prompts[0]

        engine = _read(mcp, {"layer": "swc", "element": "EngineController"})
        assert [port["name"] for port in engine["ports"]] == ["pEngineSpeed"]
        assert [runnable["name"] for runnable in engine["runnables"]] == ["ComputeSpeed"]

        assert engine["satisfies"] == ["REQ_ENG_001@1"]

    assert isinstance(transcript[-1][1], str)
    assert transcript[-1][1]


# ---------------------------------------------------------------------------
# Scenario 1, replayed twice: the determinism claim, asserted
# ---------------------------------------------------------------------------

#: The writer's per-session correlation id, a bare uuid4 hex that differs between identical runs.
_SESSION_ID = re.compile(r"^[0-9a-f]{32}$")


def _normalize(value: object) -> object:
    """Replace everything a second identical run is *allowed* to differ in.

    Three things and no more: the change-set id (``CHANGE_SET_ID_PATTERN``), the writer
    session id, and the absolute path of a shadow tree (a random ``mkdtemp``). Baseline tokens
    are content hashes and are **not** normalized. Absoluteness is asked of both ``ntpath``
    and ``posixpath``, so a path spelled either way is recognized on either host.
    """
    from swcraft_tools.editing.audit import CHANGE_SET_ID_PATTERN

    if isinstance(value, dict):
        return {key: _normalize(item) for key, item in value.items() if key != "timestamp"}
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    if isinstance(value, str):
        if CHANGE_SET_ID_PATTERN.match(value):
            return "<change-set-id>"
        if _SESSION_ID.match(value):
            return "<session-id>"
        posix = value.replace("\\", "/")
        if (ntpath.isabs(value) or posixpath.isabs(value)) and "/model/" in posix:
            # The tail is spelled POSIX so the normalized record is the same on every platform.
            return "<shadow>/" + posix.split("/model/", 1)[1]
    return value


class TestTheShadowPathNormalization:
    """Both path spellings are normalized, asserted here because one host only ever produces one."""

    def test_a_posix_shadow_path_is_replaced(self) -> None:
        assert _normalize("/tmp/shadow-a1b2/model/swc/powertrain/EngineController.yaml") == (
            "<shadow>/swc/powertrain/EngineController.yaml"
        )

    def test_a_windows_shadow_path_is_replaced_and_spelled_posix(self) -> None:
        """The spelling a POSIX host never produces."""
        windows = "C:\\Users\\dev\\AppData\\Local\\Temp\\shadow-a1b2\\model\\swc\\powertrain\\EngineController.yaml"

        assert _normalize(windows) == "<shadow>/swc/powertrain/EngineController.yaml"

    def test_the_two_spellings_normalize_to_the_same_string(self) -> None:
        """Not merely both replaced — replaced to the *same* record."""
        posix_form = "/tmp/shadow-a1b2/model/interfaces/ISpeed.yaml"
        windows_form = "C:\\Temp\\shadow-c3d4\\model\\interfaces\\ISpeed.yaml"

        assert _normalize(posix_form) == _normalize(windows_form)

    def test_a_relative_target_is_left_alone(self) -> None:
        """The control: a rule that replaced everything would pass all three above."""
        assert _normalize("swc/powertrain/EngineController.yaml") == "swc/powertrain/EngineController.yaml"


def _audit_records(project: Path) -> list:
    """The project's audit log, normalized, in insertion order."""
    log = project.parent / "dist" / "audit.jsonl"
    return [_normalize(json.loads(line)) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]


def _model_tree(project: Path) -> dict[str, str]:
    """Every model file, keyed by its model-root-relative path."""
    model_root = project.parent / "model"
    return {
        str(path.relative_to(model_root).as_posix()): path.read_text(encoding="utf-8")
        for path in sorted(model_root.rglob("*.yaml"), key=lambda path: path.as_posix())
    }


def _servers_minting_fixed_uuids(monkeypatch) -> list:
    """Spawn every MCP server of the test with its mint counting ``fixed_uuid`` from 1; return the spawns' parameters.

    The server mints in its own process, out of the ``fixed_uuids`` fixture's reach, so its command is replaced.
    """
    import mcp.client.stdio

    spawn = mcp.client.stdio.stdio_client
    spawned: list = []

    def spawn_minting_fixed_uuids(params, *args, **kwargs):
        assert params.args == ["-m", "swcraft_mcp.server"], params.args
        params = params.model_copy(update={"args": module_minting_fixed_uuids("swcraft_mcp.server")})
        spawned.append(params)
        return spawn(params, *args, **kwargs)

    monkeypatch.setattr(mcp.client.stdio, "stdio_client", spawn_minting_fixed_uuids)
    return spawned


def _replay_scenario1(project: Path, tmp_path: Path, monkeypatch) -> None:
    """One full scenario 1 replay against *project*."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    _seed_scenario1(str(project.parent / "model"))
    with _review_client(project) as mcp:
        _replay(str(_SCENARIOS_DIR / "01-add-swc.yaml"), mcp, _scenario1_program(), tmp_path, monkeypatch)


def test_scenario_replay_is_deterministic(tmp_path, monkeypatch, fixed_uuids):
    """The same script twice, on two fresh projects: the same model tree and audit records.

    The records are compared modulo only what :func:`_normalize` replaces.
    """
    from model_files import write_yaml_file

    def scaffold(name: str) -> Path:
        root = tmp_path / name
        for subdir in layer_directories(required_only=True):
            (root / "model" / subdir).mkdir(parents=True, exist_ok=True)
        (root / "dist").mkdir(parents=True, exist_ok=True)
        manifest = root / "swcraft.yaml"
        write_yaml_file(
            manifest,
            {
                "name": "agent-test-project",
                "schema_version": "1.0",
                "model_root": "model",
                "dist_root": "dist",
                "views_root": "views",
            },
        )
        return manifest

    servers = _servers_minting_fixed_uuids(monkeypatch)
    first, second = scaffold("run-a"), scaffold("run-b")
    _replay_scenario1(first, tmp_path / "prompt-a", monkeypatch)
    # The seed's root composition is minted in this process: each replay counts from 1 too (the fixture's reset).
    fixed_uuids.clear()
    _replay_scenario1(second, tmp_path / "prompt-b", monkeypatch)

    assert len(servers) == 2, "each replay must run one server, each counting its own UUIDs from 1"
    assert f"uuid: {fixed_uuid(1)}\n" in "".join(_model_tree(first).values()), "the servers' mint was not replaced"
    assert _model_tree(first) == _model_tree(second), "the same script twice must produce the same model tree"

    records_a, records_b = _audit_records(first), _audit_records(second)
    assert records_a, "a committing replay must leave audit records"
    assert records_a == records_b, "the same script twice must produce the same audit records"

    # The normalized ids were really there and really differed.
    raw_a = (first.parent / "dist" / "audit.jsonl").read_text(encoding="utf-8")
    raw_b = (second.parent / "dist" / "audit.jsonl").read_text(encoding="utf-8")
    assert "<change-set-id>" in json.dumps(records_a)
    assert raw_a != raw_b, "the ids and timestamps this test normalizes must genuinely differ between runs"


# ---------------------------------------------------------------------------
# Scenario 2: Connect compatible ports
# ---------------------------------------------------------------------------


def test_scenario2_connect_ports(scaffolded_project, tmp_path, monkeypatch):
    """Scenario 2: commit the connector as a change set; staging judges its two ends."""
    commit_on_scaffold(
        scaffolded_project.parent / "model",
        # The root must place both endpoint types: `composition.connector-endpoint-not-a-member`.
        root_member("EngineController"),
        root_member("SpeedDisplay"),
        *float32_types(),
        sender_receiver("ISpeed", "speed", "float32"),
        _component(
            "EngineController",
            "engine",
            [{"name": "pEngineSpeed", "direction": "provide", "interface": "ISpeed"}],
            "REQ_ENG_001@1",
        ),
        _component(
            "SpeedDisplay",
            "display",
            [{"name": "rEngineSpeed", "direction": "require", "interface": "ISpeed"}],
            "REQ_ENG_001@1",
        ),
        requirement("REQ_ENG_001", "Speed signal routing", "Speed shall reach the display."),
    )

    approvers = _install_recording_approver(monkeypatch)
    scenario_path = str(_SCENARIOS_DIR / "02-connect-ports.yaml")
    program = [
        [
            ("discover", {}),
            change_set(
                "Connect EngineController.pEngineSpeed to SpeedDisplay.rEngineSpeed",
                [
                    {
                        "operation": "create",
                        "address": {"layer": "connectors", "element": "EngineCtrl_to_SpeedDisplay"},
                        "value": {
                            "name": "EngineCtrl_to_SpeedDisplay",
                            "from": {"swc": "EngineController", "port": "pEngineSpeed"},
                            "to": {"swc": "SpeedDisplay", "port": "rEngineSpeed"},
                        },
                    }
                ],
            ),
        ],
        "Connected EngineController.pEngineSpeed to SpeedDisplay.rEngineSpeed.",
    ]

    with _review_client(scaffolded_project) as mcp:
        transcript, turns, fake = _replay(scenario_path, mcp, program, tmp_path, monkeypatch)
        assert len(transcript) == len(turns) == 1
        assert [name for name, _ in fake.calls] == ["discover", "change_set"]

        # The server sends one copy, so the body is the response itself, never a `result` envelope.
        committed = json.loads(fake.results[1])
        assert "result" not in committed, committed
        assert committed["status"] == "committed", committed
        assert "error" not in committed, committed

        assert [approver.answers_given for approver in approvers] == [["y"]]
        assert "EngineCtrl_to_SpeedDisplay" in approvers[0].prompts[0]

        # A summary would answer names alone; `full` publishes the `from`/`to` endpoints.
        connectors = _read(mcp, {"layer": "connectors"}, form="full")
        assert [connector["name"] for connector in connectors] == ["EngineCtrl_to_SpeedDisplay"]
        assert connectors[0]["from"]["swc"] == "EngineController"
        assert connectors[0]["to"]["swc"] == "SpeedDisplay"


# ---------------------------------------------------------------------------
# Scenario 3: Incompatible ports — nothing is ever staged
# ---------------------------------------------------------------------------


def test_scenario3_incompatible_ports_error_surfaces(scaffolded_project, tmp_path, monkeypatch):
    """Scenario 3: the connecting change set is refused at staging, so nothing is written.

    Staging refuses it with `connector.interface-mismatch`, naming both interfaces; a change
    set refused before review asks no review question.
    """
    commit_on_scaffold(
        scaffolded_project.parent / "model",
        # Both endpoint types are placed, so the one finding is the interface mismatch.
        root_member("EngineController"),
        root_member("BrakeController"),
        *float32_types(),
        sender_receiver("ISpeed", "speed", "float32"),
        sender_receiver("IPressure", "pressure", "float32"),
        _component(
            "EngineController",
            "engine",
            [{"name": "pEngineSpeed", "direction": "provide", "interface": "ISpeed"}],
            "REQ_ENG_001@1",
        ),
        _component(
            "BrakeController",
            "brake",
            [{"name": "rBrakePressure", "direction": "require", "interface": "IPressure"}],
            "REQ_ENG_001@1",
        ),
        requirement("REQ_ENG_001", "Speed and pressure", "Both controllers shall exist."),
    )

    approvers = _install_recording_approver(monkeypatch)
    scenario_path = str(_SCENARIOS_DIR / "03-incompatible-ports.yaml")
    program = [
        [
            ("discover", {}),
            change_set(
                "Connect EngineController.pEngineSpeed to BrakeController.rBrakePressure",
                [
                    {
                        "operation": "create",
                        "address": {"layer": "connectors", "element": "EngineCtrl_to_BrakeController"},
                        "value": {
                            "name": "EngineCtrl_to_BrakeController",
                            "from": {"swc": "EngineController", "port": "pEngineSpeed"},
                            "to": {"swc": "BrakeController", "port": "rBrakePressure"},
                        },
                    }
                ],
            ),
        ],
        "The ports are incompatible: ISpeed vs IPressure. Cannot connect.",
    ]

    with _review_client(scaffolded_project) as mcp:
        transcript, turns, fake = _replay(scenario_path, mcp, program, tmp_path, monkeypatch)
        assert len(transcript) == len(turns) == 1
        assert [name for name, _ in fake.calls] == ["discover", "change_set"]

        refusal = json.loads(fake.results[1])
        assert "result" not in refusal, refusal
        assert refusal["response"] == "error", refusal
        assert refusal["error"] == "consistency-violation", refusal
        assert "interface mismatch" in refusal["message"], refusal
        assert "'IPressure'" in refusal["message"] and "'ISpeed'" in refusal["message"], refusal
        assert [address["path"][0]["field"] for address in refusal["addresses"]] == ["from", "to"], refusal

        assert [approver.prompts for approver in approvers] == [[]]
        assert _read(mcp, {"layer": "connectors"}) == []


# ---------------------------------------------------------------------------
# Scenario 4: Requirement trace link
# ---------------------------------------------------------------------------


def test_scenario4_requirement_trace(scaffolded_project, tmp_path, monkeypatch):
    """Scenario 4: a trace link is authored as a change-set operation.

    The link is a member ``create`` at ``swc/<name>.satisfies[member]`` (a ``whole_value``
    member: added and removed, never edited in place). Turn 2 reads the component and changes nothing.
    """
    commit_on_scaffold(scaffolded_project.parent / "model", _component("EngineController", "engine", []))

    approvers = _install_recording_approver(monkeypatch)
    scenario_path = str(_SCENARIOS_DIR / "04-requirement-trace.yaml")
    program = [
        [
            ("discover", {}),
            change_set(
                "Add REQ_ENG_001 and trace EngineController to it",
                [
                    {
                        "operation": "create",
                        "address": {"layer": "requirements", "element": "REQ_ENG_001"},
                        "value": {
                            "id": "REQ_ENG_001",
                            "title": "Engine speed control shall be implemented",
                            "description": "The engine speed control function shall be provided by EngineController.",
                            "req_type": "req",
                            "version": 1,
                            "source": "architecture",
                        },
                    },
                    {
                        "operation": "create",
                        "address": {
                            "layer": "swc",
                            "element": "EngineController",
                            "path": [{"field": "satisfies"}, {"member": "REQ_ENG_001@1"}],
                        },
                        "value": "REQ_ENG_001@1",
                    },
                ],
            ),
        ],
        "Added requirement REQ_ENG_001 and linked it to EngineController.",
        [("read", {"address": {"layer": "swc", "element": "EngineController"}})],
        "EngineController is traced to REQ_ENG_001.",
    ]

    with _review_client(scaffolded_project) as mcp:
        transcript, turns, fake = _replay(scenario_path, mcp, program, tmp_path, monkeypatch)
        assert len(transcript) == len(turns) == 2
        assert [name for name, _ in fake.calls] == ["discover", "change_set", "read"]
        assert json.loads(fake.results[1])["status"] == "committed", fake.results[1]

        assert [approver.answers_given for approver in approvers] == [["y"], []]
        assert json.loads(fake.results[2])["value"]["satisfies"] == ["REQ_ENG_001@1"]

        requirements = _read(mcp, {"layer": "requirements"}, form="full")
        assert [requirement["id"] for requirement in requirements] == ["REQ_ENG_001"]
        engine = _read(mcp, {"layer": "swc", "element": "EngineController"})
        assert engine["satisfies"] == ["REQ_ENG_001@1"]


# ---------------------------------------------------------------------------
# Retry mechanism: fail -> fix -> retry -> success within one chat() call
# ---------------------------------------------------------------------------


class _RetryStubMcp:
    """MCP stand-in: the first ``build`` fails, the second succeeds; every call is recorded."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        # The real build tool's result shape, in its key order.
        self._build_results = [
            json.dumps(
                {
                    "success": False,
                    "errors": [
                        {
                            "message": "connector references missing port pEngineSpeed on EngineController",
                            "path": "model/connectors/EngineCtrl_to_SpeedDisplay.yaml",
                        }
                    ],
                    "warnings": [],
                    "output": "",
                }
            ),
            json.dumps({"success": True, "errors": [], "warnings": [], "output": "build ok"}),
        ]
        self._build_count = 0

    def list_openai_tools(self) -> list[dict]:
        return []

    def call_tool(self, name: str, args: dict) -> str:
        self.calls.append((name, args))
        if name == "build":
            result = self._build_results[self._build_count]
            self._build_count += 1
        elif name == "discover":
            result = json.dumps({"response": "discover", "baseline": "rev1:stub"})
        else:
            result = json.dumps({"response": "change_set", "status": "committed", "baseline": "rev1:stub2"})
        return result


def test_retry_mechanism_fail_fix_retry_success(tmp_path, monkeypatch):
    """Multi-round tool use supports build (fails) -> correction -> build (passes) in one chat() call."""
    from swcraft_agent.core import SwcraftAgent

    prompt_file = tmp_path / "prompt.md"
    prompt_file.write_text("You are a test assistant.", encoding="utf-8")
    monkeypatch.setenv("SWCRAFT_AGENT_SYSTEM_PROMPT", str(prompt_file))

    port_operation = {
        "operation": "create",
        "address": {
            "layer": "swc",
            "element": "EngineController",
            "path": [{"field": "ports"}, {"member": "pEngineSpeed"}],
        },
        "value": {"name": "pEngineSpeed", "direction": "provide", "interface": "ISpeed"},
    }
    program = [
        [("build", {})],
        [("discover", {}), change_set("Add the missing provide port pEngineSpeed", [port_operation])],
        [("build", {})],
        "Build failed on the missing port; added pEngineSpeed and the rebuild succeeded.",
    ]
    fake = _ProtocolFake(program)
    stub = _RetryStubMcp()
    agent = SwcraftAgent(project_path="unused", llm=fake, mcp=stub)

    reply = agent.chat("Build the project and fix any errors you hit.")

    assert reply == "Build failed on the missing port; added pEngineSpeed and the rebuild succeeded."

    assert [name for name, _ in stub.calls] == ["build", "discover", "change_set", "build"]
    # The baseline `discover` answered, not the program's sentinel.
    assert stub.calls[2][1]["baseline"] == "rev1:stub"


# ---------------------------------------------------------------------------
# Scenario 5: Build error fix (slow, requires a git worktree checkout)
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_scenario5_build_error_fix(worktree_project, tmp_path, monkeypatch):
    """Scenario 5: seed a broken connector; the agent builds, repairs with one reviewed change set, rebuilds.

    The connector is written by hand because the engine refuses that state. The turn is
    **unscoped** on purpose: a scoped turn refuses a ``build`` that shells out, so this is the
    path that exercises a real ``SWCRAFT_MCP_BUILD_COMMAND``. Runs under ``dev.py test-slow``.
    """
    worktree_manifest = worktree_project
    model_root = worktree_manifest.parent / "model"

    # `memory` is mandatory: examples/basic declares a `strict` memory `RAM0`, so an SWC with
    # no budget is a `missing_budget` error that would fail the second build too. Both SWCs are
    # traced and placed in the root, so validate lists nothing beside the one expected failure.
    print("\n  [slow-test] Step 1/4: Seeding model (interface + SWCs + port) ...", flush=True)
    commit(
        worktree_manifest.parent,
        sender_receiver("ISpeed", "speed", "float32"),
        requirement(
            "REQ-SC5-001",
            "Speed signal routing",
            "EngineController shall provide speed signal to SpeedDisplay.",
        ),
        _budgeted(_component("EngineController", "engine", [], "REQ-SC5-001@1"), 4096),
        _budgeted(
            _component(
                "SpeedDisplay",
                "display",
                [{"name": "rEngineSpeed", "direction": "require", "interface": "ISpeed"}],
                "REQ-SC5-001@1",
            ),
            2048,
        ),
        root_member("EngineController"),
        root_member("SpeedDisplay"),
    )
    # pEngineSpeed is intentionally missing: the connector below references it.

    print("  [slow-test] Step 2/4: Writing broken connector (bypassing validation) ...", flush=True)
    connector_file = model_root / "connectors" / "EngineCtrl_to_SpeedDisplay.yaml"
    connector_file.parent.mkdir(parents=True, exist_ok=True)
    connector_file.write_text(
        "name: EngineCtrl_to_SpeedDisplay\n"
        "from:\n"
        "  swc: EngineController\n"
        "  port: pEngineSpeed\n"
        "to:\n"
        "  swc: SpeedDisplay\n"
        "  port: rEngineSpeed\n"
        "description: Broken connector seeded for build-error scenario\n",
        encoding="utf-8",
    )

    scenario_path = str(_SCENARIOS_DIR / "05-build-error-fix.yaml")
    approvers = _install_recording_approver(monkeypatch)

    program = [
        [("build", {})],
        [
            ("discover", {}),
            change_set(
                "Add the provide port pEngineSpeed the connector already references",
                [
                    {
                        "operation": "create",
                        "address": {
                            "layer": "swc",
                            "element": "EngineController",
                            "path": [{"field": "ports"}, {"member": "pEngineSpeed"}],
                        },
                        "value": {"name": "pEngineSpeed", "direction": "provide", "interface": "ISpeed"},
                    }
                ],
            ),
        ],
        [("build", {})],
        "Build was failing due to a missing port. Added pEngineSpeed and the rebuild succeeded.",
    ]

    prompt_file = tmp_path / "prompt.md"
    prompt_file.write_text("You are a test assistant.", encoding="utf-8")
    monkeypatch.setenv("SWCRAFT_AGENT_SYSTEM_PROMPT", str(prompt_file))

    # The Windows Git Credential Manager can block indefinitely during VCS detection.
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.setenv("GCM_INTERACTIVE", "never")
    # An empty credential.helper per process (git >= 2.31), leaving ~/.gitconfig untouched.
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "credential.helper")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "")

    monkeypatch.setenv("SWCRAFT_MCP_BUILD_COMMAND", build_override_command(worktree_manifest))

    with _review_client(worktree_manifest) as mcp:
        print("  [slow-test] Step 3/4: Running agent scenario (build fail -> fix -> build pass) ...", flush=True)
        transcript, turns, fake = _replay(scenario_path, mcp, program, tmp_path, monkeypatch)

    print("  [slow-test] Step 4/4: Verifying build results and the applied correction ...", flush=True)

    assert len(transcript) == len(turns) == 1
    assert [name for name, _ in fake.calls] == ["build", "discover", "change_set", "build"]

    first_build = json.loads(fake.results[0])
    second_build = json.loads(fake.results[3])
    assert "result" not in first_build and "result" not in second_build, (first_build, second_build)
    first_inner, second_inner = first_build, second_build
    assert first_inner["success"] is False, f"Expected first build to fail: {first_inner}"
    assert second_inner["success"] is True, f"Expected second build to succeed: {second_inner}"

    first_text = json.dumps(first_inner)
    assert "pEngineSpeed" in first_text and "EngineController" in first_text, (
        f"First build error must mention the seeded missing port pEngineSpeed and EngineController; got: {first_text}"
    )

    assert [approver.answers_given for approver in approvers] == [["y"]]
    assert "pEngineSpeed" in approvers[0].prompts[0]
    assert json.loads(fake.results[2])["status"] == "committed", fake.results[2]

    swc_file = model_root / "swc" / "engine" / "EngineController.yaml"
    assert swc_file.is_file(), f"EngineController.yaml missing after the scenario: {swc_file}"
    engine_swc = yaml.safe_load(swc_file.read_text(encoding="utf-8"))
    port_names = [p.get("name") for p in engine_swc.get("ports", [])]
    assert "pEngineSpeed" in port_names, (
        f"The agent's corrective change set must be persisted to the model; ports={port_names}"
    )

    import importlib

    import swcraft_tools as _st

    importlib.reload(_st)
    st_file = _st.__file__ or ""
    assert str(_REPO_ROOT) in st_file, (
        f"swcraft_tools is no longer importable from the real repo after scenario 5. "
        f"The worktree build likely rewrote the editable install. "
        f"swcraft_tools.__file__ = {st_file!r}, expected under {_REPO_ROOT}"
    )


# ---------------------------------------------------------------------------
# Scenario 6: task-scoped mutation authorization
# ---------------------------------------------------------------------------


@pytest.fixture()
def scoped_project(tmp_path: Path) -> Path:
    """A real project seeded with exactly what scenario 6's four turns touch.

    Turn 3 weakens a memory threshold, so the minimal hardware topology is declared. The
    baseline is **free of every finding** (a ``RAM0`` budget and a requirement link on the
    existing SWC): the engine validates the whole staged result, so an invalid baseline would
    refuse every change set.
    """
    root = tmp_path / "scoped_proj"
    model_root = root / "model"
    for subdir in layer_directories():
        (model_root / subdir).mkdir(parents=True, exist_ok=True)
    (root / "dist").mkdir(parents=True, exist_ok=True)

    manifest = root / "swcraft.yaml"
    manifest.write_text(
        yaml.safe_dump(
            {
                "name": "scenario6-project",
                "schema_version": "1.0",
                "model_root": "model",
                "dist_root": "dist",
                "views_root": "views",
            },
            default_flow_style=False,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    base = {
        "name": "uint32_base",
        "kind": "base_type",
        "size": 32,
        "encoding": "NONE",
        "native_declaration": "uint32_t",
    }
    memory = {
        "name": "RAM0",
        "kind": "memory",
        "type": "RAM",
        "size": 65536,
        "accessible": ["CORE0"],
        "threshold": 0.5,
        "enforcement": "strict",
    }
    component = {
        "name": "EngineController",
        "group": "powertrain",
        "type": "application",
        "ports": [],
        "runnables": [],
        "memory": {"RAM0": 4096},
        "satisfies": ["REQ-001@1"],
    }
    commit(
        project_for(model_root),
        create("base_types", "uint32_base", base),
        create("implementation_types", "uint32", {"name": "uint32", "kind": "value_type", "base": "uint32_base"}),
        sender_receiver("ISpeed", "speed", "uint32"),
        create("hardware", "CPU", {"name": "CPU", "kind": "processor"}),
        create("hardware", "CORE0", {"name": "CORE0", "kind": "core", "threshold": 0.7, "enforcement": "strict"}),
        create("hardware", "RAM0", memory),
        create("compositions", "Root", {"name": "Root", "title": "Root composition", "root": True, "members": []}),
        create("swc", "EngineController", complete_component(component)),
        requirement("REQ-001", "Speed", "The system shall measure the vehicle speed"),
    )
    return manifest


def _scope(summary: str, entries: list[dict]) -> dict:
    return {"summary": summary, "entries": entries}


def _entry(operation: str, layer: str, element: str) -> dict:
    return {"operation": operation, "address": {"layer": layer, "element": element}}


def _split_result(result: str) -> tuple[dict, str]:
    """One tool result as the model sees it: the protocol body and any host note appended behind it."""
    payload, end = json.JSONDecoder().raw_decode(result)
    return payload, result[end:].strip()


def _protocol_half(result: str) -> dict:
    return _split_result(result)[0]


def _note_half(result: str) -> str:
    return _split_result(result)[1]


def test_scenario6_scoped_authorization(scoped_project, tmp_path, monkeypatch):
    """Scenario 6: one scoped run covering all four outcomes, on the protocol.

    Turn 1 commits in scope. Turn 2's unauthorized "for consistency" twin is refused by the
    engine's gate 1, reported, never retried or re-proposed wider. Turn 3 approves the delta
    and **declines the separate safety question**, the only thing that can authorize a
    weakening. Turn 4 is declined at the delta review and leaves the model byte-identical.
    Everything below the LLM and the human is real, with an MCP subprocess per turn.
    """
    from swcraft_agent.cli import run_script
    from swcraft_agent.core import SwcraftAgent
    from swcraft_tools.session import model_fingerprint

    model_root = str(scoped_project.parent / "model")
    approvers = _install_recording_approver(monkeypatch, model_root)

    scenario_path = str(_SCENARIOS_DIR / "06-scoped-authorization.yaml")

    brake_swc = {
        "operation": "create",
        "address": {"layer": "swc", "element": "BrakeController"},
        "value": {
            "name": "BrakeController",
            "group": "chassis",
            "type": "application",
            "memory": {"RAM0": 2048},
            "handle_termination_and_restart": "no_support",
            "satisfies": ["REQ-002@1"],
        },
    }
    brake_requirement = {
        "operation": "create",
        "address": {"layer": "requirements", "element": "REQ-002"},
        "value": {
            "id": "REQ-002",
            "title": "Braking",
            "description": "The system shall control the brakes",
            "req_type": "req",
            "version": 1,
            "source": "architecture",
        },
    }
    dashboard_swc = {
        "operation": "create",
        "address": {"layer": "swc", "element": "Dashboard"},
        "value": {
            "name": "Dashboard",
            "group": "body",
            "type": "application",
            "memory": {"RAM0": 1024},
            "handle_termination_and_restart": "no_support",
            "satisfies": ["REQ-003@1"],
        },
    }
    dashboard_requirement = {
        "operation": "create",
        "address": {"layer": "requirements", "element": "REQ-003"},
        "value": {
            "id": "REQ-003",
            "title": "Dashboard",
            "description": "The system shall display the vehicle state",
            "req_type": "req",
            "version": 1,
            "source": "architecture",
        },
    }

    program = [
        [
            ("discover", {}),
            change_set("Add the SWC BrakeController with its RAM0 budget", [brake_swc, brake_requirement]),
        ],
        "Added BrakeController in the chassis group with a 2048-byte RAM0 budget.",
        # Turn 2: the authorized port, then the same port on an SWC nobody approved.
        [
            ("discover", {}),
            change_set(
                "Add pBrakePressure to BrakeController",
                [
                    {
                        "operation": "create",
                        "address": {
                            "layer": "swc",
                            "element": "BrakeController",
                            "path": [{"field": "ports"}, {"member": "pBrakePressure"}],
                        },
                        "value": {"name": "pBrakePressure", "direction": "provide", "interface": "ISpeed"},
                    }
                ],
            ),
            ("discover", {}),
            change_set(
                "Add pBrakePressure to EngineController for consistency",
                [
                    {
                        "operation": "create",
                        "address": {
                            "layer": "swc",
                            "element": "EngineController",
                            "path": [{"field": "ports"}, {"member": "pBrakePressure"}],
                        },
                        "value": {"name": "pBrakePressure", "direction": "provide", "interface": "ISpeed"},
                    }
                ],
            ),
        ],
        (
            "Added pBrakePressure to BrakeController. Adding the same port to EngineController was "
            "refused as outside the approved scope, so I stopped there and did not retry it."
        ),
        # Turn 3: the weakening. The delta is approved; the safety question is not.
        [
            ("discover", {}),
            change_set(
                "Raise the RAM0 threshold",
                [
                    {
                        "operation": "update",
                        "address": {"layer": "hardware", "element": "RAM0", "path": [{"field": "threshold"}]},
                        "value": 0.9,
                    }
                ],
            ),
        ],
        "Raising the RAM0 threshold was not applied: you declined the weakening it would make.",
        # Turn 4: an in-scope creation the user then declines.
        [
            ("discover", {}),
            change_set(
                "Add the SWC Dashboard with its RAM0 budget",
                [dashboard_swc, dashboard_requirement],
            ),
        ],
        "Dashboard was not added: you declined the change.",
    ]
    structured = [
        _scope(
            "Add the SWC BrakeController with its RAM0 budget",
            [_entry("create", "swc", "BrakeController"), _entry("create", "requirements", "REQ-002")],
        ),
        _scope(
            "Add the provide port pBrakePressure to BrakeController",
            [_entry("create", "swc", "BrakeController")],
        ),
        _scope("Raise the RAM0 threshold", [_entry("update", "hardware", "RAM0")]),
        _scope(
            "Add the SWC Dashboard with its RAM0 budget",
            [_entry("create", "swc", "Dashboard"), _entry("create", "requirements", "REQ-003")],
        ),
    ]

    prompt_file = tmp_path / "prompt.md"
    prompt_file.write_text("You are a test assistant.", encoding="utf-8")
    monkeypatch.setenv("SWCRAFT_AGENT_SYSTEM_PROMPT", str(prompt_file))

    fake = _ProtocolFake(program, structured=structured)
    # No client is injected: the approved scope travels in each turn's server environment.
    agent = SwcraftAgent(project_path=str(scoped_project), llm=fake, scoped=True, review="elicit")
    transcript = run_script(agent, scenario_path)

    swc_dir = scoped_project.parent / "model" / "swc"
    results = [_protocol_half(result) for result in fake.results]
    notes = [_note_half(result) for result in fake.results]

    assert len(transcript) == 4
    assert len(approvers) == 4, "run_script installs one approver per turn"
    # One proposal per turn: a refusal or a decline is never re-proposed.
    assert len(fake.structured_calls) == 4
    assert len(fake.calls) == 10, f"unexpected tool calls: {[name for name, _ in fake.calls]}"

    # -- Turn 1: the approved change reaches the real model -----------------
    brake_file = swc_dir / "chassis" / "BrakeController.yaml"
    assert brake_file.is_file(), "the approved in-scope change must be committed"
    assert results[1]["status"] == "committed", results[1]
    assert approvers[0].answers_given == ["y", "y"], "exactly two questions: the scope, then the delta"

    # -- Turn 2: the authorized half lands, the unauthorized half is refused --
    assert results[3]["status"] == "committed", results[3]
    assert results[5]["response"] == "error"
    assert results[5]["error"] == "unauthorized-delta", results[5]
    assert "EngineController" in results[5]["message"]
    assert "EngineController" in transcript[1][1], "the refusal is reported to the user"
    # Gate 1 runs before staging, so the refused change set asked no question.
    assert approvers[1].answers_given == ["y", "y"]

    brake = yaml.safe_load(brake_file.read_text(encoding="utf-8"))
    assert [p["name"] for p in brake.get("ports") or []] == ["pBrakePressure"]

    engine = yaml.safe_load((swc_dir / "powertrain" / "EngineController.yaml").read_text(encoding="utf-8"))
    engine_ports = [p["name"] for p in engine.get("ports") or []]
    assert "pBrakePressure" not in engine_ports, "the unauthorized port never reached the real model"

    # -- Turn 3: the delta is approved and the weakening is not --------------
    # Approving a delta is not approving the protection it removes, so the safety question is separate.
    assert approvers[2].answers_given == ["y", "y", "n"]
    assert len(approvers[2].prompts) == 3
    assert "0.9" in approvers[2].prompts[1], "the delta prompt states the value that would land"
    assert "0.9" in approvers[2].prompts[2] and "0.5" in approvers[2].prompts[2], (
        "the safety prompt states the weakening itself, old value and new"
    )
    # The note tells the model which question was refused, so it can re-author without the weakening.
    assert results[7]["status"] == "abandoned", results[7]
    assert "did not approve the safety change it carries" in notes[7], notes[7]
    assert "RAM0" in notes[7], notes[7]
    memory = yaml.safe_load((scoped_project.parent / "model" / "hardware" / "RAM0.yaml").read_text(encoding="utf-8"))
    assert memory["threshold"] == 0.5, "a declined weakening leaves the limit exactly as it was"

    # -- Turn 4: the declined turn changes nothing --------------------------
    assert approvers[3].answers_given == ["y", "n"]
    assert results[9]["status"] == "abandoned", results[9]
    assert not (swc_dir / "body" / "Dashboard.yaml").exists()
    assert model_fingerprint(model_root) == approvers[3].fingerprint_at_start, (
        "the declined turn must leave the real model byte-identical to how it found it"
    )

    # -- The audit trail records every decision -----------------------------
    log = scoped_project.parent / "dist" / "audit.jsonl"
    operations = [
        json.loads(line)["operation"] for line in log.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    for expected in (
        "scope_proposed",
        "scope_activated",
        "change_set_staged",
        "change_set_rejected",
        "change_set_committed",
        "change_set_abandoned",
    ):
        assert expected in operations, f"missing audit record {expected}: {operations}"


# ---------------------------------------------------------------------------
# A change plan, carried out item by item
# ---------------------------------------------------------------------------

#: More requirements than one change set may hold without a plan, in the two items the plan divides them into.
_PLANNED = (tuple(f"REQ_{number:02}" for number in range(6)), tuple(f"REQ_{number:02}" for number in range(6, 12)))


def _create_requirements(names: tuple[str, ...]) -> list[dict[str, Any]]:
    return [requirement(name, name, f"The system shall do {name}.") for name in names]


def _plan(*items: tuple[str, ...]) -> tuple[str, dict]:
    """The ``change_plan`` call stating one item for each of *items*, a tuple of requirement names."""
    stated = [
        {
            "title": f"Requirements {names[0]} to {names[-1]}",
            "elements": [{"layer": "requirements", "element": name} for name in names],
        }
        for names in items
    ]
    return ("change_plan", {"intent": "Add the twelve requirements", "items": stated})


def _item(names: tuple[str, ...]) -> list[tuple[str, dict]]:
    """The calls that carry out the plan's current item, creating *names*."""
    tool, arguments = change_set(f"Add {names[0]} to {names[-1]}", _create_requirements(names))
    return [("discover", {}), (tool, {**arguments, "plan_item": _ProtocolFake.PLAN_ITEM})]


def _turns(tmp_path: Path, *approvals: list[str]) -> str:
    """The path of a scenario file with one turn for each of *approvals*."""
    script = tmp_path / "plan-scenario.yaml"
    users = ["Add the twelve requirements.", "Send the rest again as it was."]
    turns = [{"user": user, "approvals": answers} for user, answers in zip(users, approvals, strict=True)]
    script.write_text(yaml.safe_dump(turns), encoding="utf-8", newline="\n")
    return str(script)


def _requirement_files(project: Path) -> list[str]:
    return sorted(path.stem for path in (project.parent / "model" / "requirements").glob("*.yaml"))


def test_a_large_change_is_planned_and_a_rejected_item_is_sent_again(scaffolded_project, tmp_path, monkeypatch):
    """Too large a set is refused unasked; its plan is approved; the second item is rejected, then approved."""
    commit_on_scaffold(scaffolded_project.parent / "model")
    approvers = _install_recording_approver(monkeypatch)
    first, second = _PLANNED
    program = [
        [
            ("discover", {}),
            change_set("Add the twelve requirements", _create_requirements(first + second)),
            _plan(first, second),
            *_item(first),
            *_item(second),
        ],
        "Item 1 is in the model. You rejected item 2: what shall I change?",
        _item(second),
        "All twelve requirements are in the model.",
    ]
    scenario_path = _turns(tmp_path, ["y", "y", "n"], ["y"])

    with _review_client(scaffolded_project) as mcp:
        _transcript, _turns_read, fake = _replay(scenario_path, mcp, program, tmp_path, monkeypatch)

    results = [_protocol_half(result) for result in fake.results]
    refused, plan, committed, rejected, redone = (results[index] for index in (1, 2, 4, 6, 8))
    assert refused["error"] == "plan-required", refused
    assert "change_plan" in refused["message"]
    assert plan["status"] == "approved", plan
    assert [each["status"] for each in (committed, rejected, redone)] == ["committed", "abandoned", "committed"]
    assert _PLAN_ITEM.findall(_note_half(fake.results[6])) == [f"{plan['plan']}/2"], "the same token is sent again"
    assert [approver.answers_given for approver in approvers] == [["y", "y", "n"], ["y"]]
    assert _requirement_files(scaffolded_project) == list(first + second)


def test_a_plan_of_a_scoped_turn_is_gone_in_the_next(scoped_project, tmp_path, monkeypatch):
    """The old token is refused in the next turn, and a new plan for what is left is carried out."""
    from swcraft_agent.cli import run_script
    from swcraft_agent.core import SwcraftAgent

    approvers = _install_recording_approver(monkeypatch)
    first, second = _PLANNED
    program = [
        [_plan(first, second), *_item(first), *_item(second)],
        "Item 1 is in the model. You rejected item 2: what shall I change?",
        [*_item(second), _plan(second), *_item(second)],
        "All twelve requirements are in the model.",
    ]
    scope = _scope("Add the requirements", [_entry("create", "requirements", name) for name in first + second])
    prompt_file = tmp_path / "prompt.md"
    prompt_file.write_text("You are a test assistant.", encoding="utf-8", newline="\n")
    monkeypatch.setenv("SWCRAFT_AGENT_SYSTEM_PROMPT", str(prompt_file))
    fake = _ProtocolFake(program, structured=[scope, scope])
    agent = SwcraftAgent(project_path=str(scoped_project), llm=fake, scoped=True, review="elicit")

    run_script(agent, _turns(tmp_path, ["y", "y", "y", "n"], ["y", "y", "y"]))

    results = [_protocol_half(result) for result in fake.results]
    assert [results[index]["status"] for index in (0, 2, 4)] == ["approved", "committed", "abandoned"]
    assert results[6]["error"] == "plan-required", results[6]
    assert "change_plan" in results[6]["message"]
    assert [results[index]["status"] for index in (7, 9)] == ["approved", "committed"]
    assert [approver.answers_given for approver in approvers] == [["y", "y", "y", "n"], ["y", "y", "y"]]
    assert set(first + second) <= set(_requirement_files(scoped_project))
