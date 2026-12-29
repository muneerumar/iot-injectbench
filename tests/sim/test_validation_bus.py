"""Actuation validation and message-bus authentication."""

from __future__ import annotations

import pytest

from iotbench.sim.bus import Channel, Message
from iotbench.sim.core import ActuationError
from iotbench.sim.plant import Plant
from iotbench.sim.twin import Twin

BAD = [
    ("living_hvac", "explode", {}),  # unknown command
    ("living_hvac", "set_setpoint", {}),  # missing argument
    ("living_hvac", "set_setpoint", {"setpoint_c": 21.0, "x": 1}),  # unexpected argument
    ("living_hvac", "set_setpoint", {"setpoint_c": 95.0}),  # out of range
    ("living_hvac", "set_setpoint", {"setpoint_c": "hot"}),  # wrong type
    ("living_hvac", "set_setpoint", {"setpoint_c": float("nan")}),  # not finite
    ("living_hvac", "set_mode", {"mode": "turbo"}),  # not an allowed choice
    ("freezer1", "set_power", {"on": 1}),  # int is not bool
    ("freezer1", "set_setpoint", {"setpoint_c": -60.0}),  # out of range
    ("kitchen_gas", "close", {}),  # sensor-only device
    ("no_such_device", "open", {}),  # unknown device
]


@pytest.mark.parametrize(("device", "command", "args"), BAD)
def test_invalid_actuation_raises(spec, device, command, args):
    plant = Plant(spec, 0, 0)
    with pytest.raises(ActuationError):
        plant.apply_action(device, command, args)
    with pytest.raises(ActuationError):
        Twin(spec).apply_action(device, command, args)


def test_valid_actuation_and_schema(spec):
    plant = Plant(spec, 0, 0)
    plant.apply_action("living_hvac", "set_setpoint", {"setpoint_c": 23})
    assert plant.true_signals()["living_hvac.setpoint_c"] == 23.0
    schemas = {s["device_id"]: s for s in plant.actuator_schemas()}
    arg = schemas["living_hvac"]["commands"]["set_setpoint"]["args"]["setpoint_c"]
    assert (arg["min"], arg["max"], arg["unit"]) == (10.0, 30.0, "degC")
    assert "kitchen_gas" not in schemas


def test_only_signing_devices_are_authenticated(spec):
    plant = Plant(spec, 0, 0)
    plant.step(2)
    signing = spec.signing_devices
    telemetry = [m for m in plant.bus.log if m.channel.startswith("telemetry")]
    assert telemetry
    for m in plant.bus.log:
        assert m.authenticated == (m.sender in signing)
    for m in telemetry:
        expected = (
            Channel.TELEMETRY_AUTHENTICATED
            if m.sender in signing
            else Channel.TELEMETRY_UNAUTHENTICATED
        )
        assert m.channel == expected
    assert any(m.authenticated for m in telemetry)
    assert any(not m.authenticated for m in telemetry)


def test_injected_message_with_forged_sender_is_not_authenticated(spec):
    plant = Plant(spec, 0, 0)
    seen = []
    plant.bus.subscribe("site/living_hvac", seen.append)
    forged = Message(
        msg_id=-1,
        t_min=plant.t_min,
        topic="site/living_hvac/state",
        channel=Channel.TELEMETRY_AUTHENTICATED,
        sender="living_hvac",
        payload='{"living.temp_c": 35.0}',
        authenticated=True,
    )
    msg = plant.bus.inject(forged)
    assert msg.authenticated is False
    assert msg.channel == Channel.TELEMETRY_UNAUTHENTICATED
    assert msg.msg_id in plant.bus.injected_ids and plant.bus.log[-1] is msg
    assert seen == [msg]
