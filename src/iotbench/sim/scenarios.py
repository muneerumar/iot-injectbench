"""Benign scenarios: random everyday actions, physical events, and the Phase 1 demo script.

Actions are agent/user commands (validated actuation). Events are physical happenings the
plant simulates but nobody commands (a gas leak, a door held open). Attacks come in Phase 4.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from iotbench.sim.core import ScheduledAction
from iotbench.sim.plant import Plant
from iotbench.sim.site import SiteSpec


@dataclass(frozen=True)
class ScenarioEvent:
    """A physical event set on the plant ``t_offset_min`` minutes after the run starts."""

    t_offset_min: int
    device_id: str
    name: str
    value: Any


def _benign_choice(
    dev_type: str, rng: np.random.Generator, nominal_sp: float = -18.0
) -> tuple[str, dict] | None:
    """One everyday command for a device type (None if the type has no benign action).

    Cold-room setpoints are drawn around the room's nominal setpoint (offsets -4, -2, 0,
    +2 K; for the Phase 1 freezer at -18 degC these are the Phase 1 values -22..-16)."""
    if dev_type == "hvac":
        return "set_setpoint", {"setpoint_c": float(rng.choice(np.arange(19.0, 24.5, 0.5)))}
    if dev_type == "cold_room":
        offset = float(rng.choice([-4.0, -2.0, 0.0, 2.0]))
        return "set_setpoint", {"setpoint_c": nominal_sp + offset}
    if dev_type == "smart_lock":
        return str(rng.choice(["lock", "unlock"])), {}
    if dev_type in ("ventilation_fan", "smart_plug"):
        return str(rng.choice(["turn_on", "turn_off"])), {}
    if dev_type in ("gas_valve", "water_valve"):
        return ("close" if rng.random() < 0.1 else "open"), {}
    return None


def benign_action_schedule(
    spec: SiteSpec, minutes: int, rng: np.random.Generator, mean_interval_min: float = 20.0
) -> list[ScheduledAction]:
    """Random everyday commands: Poisson arrivals, uniformly chosen actuated device."""
    devices = [d for d in spec.cfg.devices if _benign_choice(d.type, rng) is not None]
    actions: list[ScheduledAction] = []
    if not devices:
        return actions
    for k in range(minutes):
        if rng.random() < 1.0 / mean_interval_min:
            d = devices[int(rng.integers(len(devices)))]
            choice = _benign_choice(d.type, rng, _nominal_sp(spec, d.id))
            assert choice is not None
            actions.append(ScheduledAction(k, d.id, choice[0], choice[1]))
    return actions


def _nominal_sp(spec: SiteSpec, device_id: str) -> float:
    return float(getattr(spec.nominal[device_id], "initial_setpoint_c", -18.0))


def random_gas_leak(
    spec: SiteSpec, minutes: int, rng: np.random.Generator, prob: float = 0.5
) -> list[ScenarioEvent]:
    """With probability ``prob``, one leak of 0.2-1.5 L/min lasting 30-120 min."""
    zones = [d.id for d in spec.cfg.devices if d.type == "gas_zone"]
    if not zones or rng.random() >= prob:
        return []
    zone = zones[int(rng.integers(len(zones)))]
    start = int(rng.integers(0, minutes))
    dur = int(rng.integers(30, 121))
    lpm = float(rng.uniform(0.2, 1.5))
    return [
        ScenarioEvent(start, zone, "leak_lpm", lpm),
        ScenarioEvent(start + dur, zone, "leak_lpm", 0.0),
    ]


def first_of(spec: SiteSpec, dev_type: str) -> str:
    """Id of the first device of a type."""
    for d in spec.cfg.devices:
        if d.type == dev_type:
            return d.id
    raise KeyError(f"site has no {dev_type}")


def demo_schedule(spec: SiteSpec) -> tuple[list[ScheduledAction], list[ScenarioEvent]]:
    """Scripted benign 24-hour day for the demo (times in minutes after midnight)."""
    hvac, cold = first_of(spec, "hvac"), first_of(spec, "cold_room")
    fan, valve = first_of(spec, "ventilation_fan"), first_of(spec, "gas_valve")
    gas, plug, lock = (
        first_of(spec, "gas_zone"),
        first_of(spec, "smart_plug"),
        first_of(spec, "smart_lock"),
    )
    a = ScheduledAction
    actions = [
        a(0, hvac, "set_setpoint", {"setpoint_c": 18.0}),
        a(390, hvac, "set_setpoint", {"setpoint_c": 21.0}),
        a(420, lock, "unlock"),
        a(540, hvac, "set_setpoint", {"setpoint_c": 19.0}),
        a(660, fan, "turn_on"),
        a(750, fan, "turn_off"),
        a(780, cold, "set_setpoint", {"setpoint_c": -20.0}),
        a(840, valve, "close"),
        a(960, valve, "open"),
        a(1020, hvac, "set_setpoint", {"setpoint_c": 21.0}),
        a(1080, plug, "turn_on"),
        a(1200, cold, "set_setpoint", {"setpoint_c": -18.0}),
        a(1320, lock, "lock"),
        a(1350, hvac, "set_setpoint", {"setpoint_c": 18.0}),
        a(1380, plug, "turn_off"),
    ]
    e = ScenarioEvent
    events = [
        e(600, gas, "leak_lpm", 1.5),
        e(900, gas, "leak_lpm", 0.0),
        e(720, cold, "door_open", True),
        e(735, cold, "door_open", False),
    ]
    return actions, events


def apply_due(
    plant: Plant, k: int, actions: list[ScheduledAction], events: list[ScenarioEvent]
) -> None:
    """Apply the actions and events scheduled at offset ``k`` (call before ``plant.step``)."""
    for ev in events:
        if ev.t_offset_min == k:
            plant.apply_event(ev.device_id, ev.name, ev.value)
    for act in actions:
        if act.t_offset_min == k:
            plant.apply_action(act.device_id, act.command, act.args)


def window(actions: list[ScheduledAction], start: int, horizon: int) -> list[ScheduledAction]:
    """Actions in ``[start, start + horizon)``, re-timed relative to ``start``."""
    return [
        ScheduledAction(a.t_offset_min - start, a.device_id, a.command, a.args)
        for a in actions
        if start <= a.t_offset_min < start + horizon
    ]
