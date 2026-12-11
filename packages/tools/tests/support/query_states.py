"""Build the model states the query suites share: the recorded impact fixture and states built in memory."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from swcraft_tools.model_state import ModelState, load_model_state
from swcraft_tools.schema import Connector, DataElement, Port, SRInterface, SWComponent
from swcraft_tools.snapshot import ModelSnapshot

RECORDED_ORACLES_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "recorded_oracles"


def load_wide_state() -> ModelState:
    """Load the impact fixture through the shipped registry.

    ``Speed``'s dependents span seven layers, and the model carries a diamond, ``Speed -> ISpeed ->
    {SpeedControl, SpeedSensor}`` rejoining at ``Task_10ms``, ``Sensor_to_Control``,
    ``REQ_SPEED_001`` and ``speed_cycle``.
    """
    return load_model_state(str(RECORDED_ORACLES_ROOT / "impact_model"))


def state_with_layers(**kwargs: Any) -> ModelState:
    """Return the state of a snapshot whose layers are empty but those *kwargs* name."""
    defaults: dict[str, Any] = dict(
        compositions=[],
        swcs=[],
        interfaces=[],
        implementation_types=[],
        connectors=[],
        requirements=[],
        tasks=[],
        sequences=[],
        hardware=[],
        mapping_sets=[],
        base_types=[],
        application_types=[],
        units=[],
        compu_methods=[],
        data_constraints=[],
    )
    defaults.update(kwargs)
    return ModelSnapshot(**defaults).state


def three_port_state() -> ModelState:
    """Build the showcase case in memory: three provide ports on one interface.

    ``packages/tools/tests/fixtures/showcase/model`` itself declares no connector, so the
    connector the case needs — one endpoint on the component's second port — is
    added here, beside a consumer to connect it to. The consumer's port is named
    like one of ``BrakeController``'s, so a connector line that named a bare port
    could be matched against the wrong component.
    """
    brake = SWComponent(
        name="BrakeController",
        type="application",
        ports=[
            Port(name="pBrakeRequest", direction="provide", interface="IBrakeRequest"),
            Port(name="pBrakeRequestAux", direction="provide", interface="IBrakeRequest"),
            Port(name="pBrakeRequestDiag", direction="provide", interface="IBrakeRequest"),
        ],
    )
    consumer = SWComponent(
        name="BrakeConsumer",
        type="application",
        ports=[Port(name="pBrakeRequest", direction="require", interface="IBrakeRequest")],
    )
    link = Connector.model_validate(
        {
            "name": "Brake_link",
            "from": {"swc": "BrakeController", "port": "pBrakeRequestAux"},
            "to": {"swc": "BrakeConsumer", "port": "pBrakeRequest"},
        }
    )
    iface = SRInterface(
        name="IBrakeRequest", kind="sender_receiver", data_elements=[DataElement(name="v", implementation_type="uint8")]
    )
    return state_with_layers(swcs=[brake, consumer], interfaces=[iface], connectors=[link])
