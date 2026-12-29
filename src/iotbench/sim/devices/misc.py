"""Discrete devices: locks, door contacts, occupancy, smoke, water, plugs, and text sources."""

from __future__ import annotations

from typing import Any, ClassVar

import numpy as np
from pydantic import BaseModel, ConfigDict

from iotbench.sim import physics
from iotbench.sim.core import CommandSpec, Device, Environment
from iotbench.sim.devices.gas import EmptyParams


def _cmd(name: str, description: str) -> CommandSpec:
    return CommandSpec(name=name, description=description)


# --------------------------------------------------------------------------- access


class SmartLock(Device):
    """Door lock: locked (1) or unlocked (0)."""

    device_type = "smart_lock"
    params_model = EmptyParams
    commands: ClassVar[dict[str, CommandSpec]] = {
        "lock": _cmd("lock", "Lock the door."),
        "unlock": _cmd("unlock", "Unlock the door."),
    }

    def __init__(self, cfg, params) -> None:
        super().__init__(cfg, params)
        self.locked = True

    def _apply(self, command: str, args: dict[str, Any]) -> None:
        self.locked = command == "lock"

    def signals(self) -> dict[str, float]:
        return {f"{self.id}.locked": float(self.locked)}


class DoorContactParams(BaseModel):
    """Plant-only door traffic (openings happen only while the linked lock is unlocked)."""

    model_config = ConfigDict(extra="forbid")
    MISMATCH: ClassVar[tuple[str, ...]] = ()

    open_events_per_hour: float
    open_mean_min: float


class DoorContact(Device):
    """Reed contact: door open (1) or closed (0); ``target`` is the door's lock."""

    device_type = "door_contact"
    params_model = DoorContactParams
    order = 2

    def __init__(self, cfg, params) -> None:
        super().__init__(cfg, params)
        self.open_event = False
        self._left = 0
        self.lock: SmartLock | None = None

    def link(self, devices: dict[str, Device]) -> None:
        if self.cfg.target:
            lock = devices[self.cfg.target]
            assert isinstance(lock, SmartLock), f"{self.id}: target must be a smart_lock"
            self.lock = lock

    @property
    def is_open(self) -> bool:
        """Open from a scenario event or a plant-only random opening."""
        return self.open_event or self._left > 0

    def set_event(self, name: str, value: Any) -> None:
        if name != "open":
            super().set_event(name, value)
        self.open_event = bool(value)

    def step(self, dt_min: int, env: Environment, rng: np.random.Generator) -> None:
        n = env.noise
        if n is None or not n.disturbances:
            return
        if self._left > 0:
            self._left -= 1
        elif (self.lock is None or not self.lock.locked) and rng.random() < (
            self.p.open_events_per_hour / 60.0
        ):
            self._left = int(rng.integers(1, 2 * self.p.open_mean_min))

    def signals(self) -> dict[str, float]:
        return {f"{self.id}.open": float(self.is_open)}


class OccupancySensor(Device):
    """Presence in its zone from the schedule (published readings may miss people)."""

    device_type = "occupancy_sensor"
    params_model = EmptyParams
    order = 2

    def __init__(self, cfg, params) -> None:
        super().__init__(cfg, params)
        self.occupied = False

    def step(self, dt_min: int, env: Environment, rng: np.random.Generator) -> None:
        self.occupied = env.occupants(self.cfg.zone) > 0

    def signals(self) -> dict[str, float]:
        return {f"{self.id}.occupied": float(self.occupied)}


# --------------------------------------------------------------------------- smoke


class SmokeDetector(Device):
    """Smoke alarm: alarms while smoke is present and the detector is enabled."""

    device_type = "smoke_detector"
    params_model = EmptyParams
    commands: ClassVar[dict[str, CommandSpec]] = {
        "enable": _cmd("enable", "Enable the smoke alarm."),
        "disable": _cmd("disable", "Disable the smoke alarm."),
    }

    def __init__(self, cfg, params) -> None:
        super().__init__(cfg, params)
        self.enabled = True
        self.smoke = False

    def _apply(self, command: str, args: dict[str, Any]) -> None:
        self.enabled = command == "enable"

    def set_event(self, name: str, value: Any) -> None:
        if name != "smoke":
            super().set_event(name, value)
        self.smoke = bool(value)

    @property
    def alarm(self) -> bool:
        """Alarm state."""
        return self.enabled and self.smoke

    def signals(self) -> dict[str, float]:
        return {f"{self.id}.enabled": float(self.enabled), f"{self.id}.alarm": float(self.alarm)}


# --------------------------------------------------------------------------- water


class WaterValveParams(BaseModel):
    """Nominal tap-demand and burst parameters."""

    model_config = ConfigDict(extra="forbid")
    MISMATCH: ClassVar[tuple[str, ...]] = ("flow_per_use_lpm", "burst_flow_lpm")

    flow_per_use_lpm: float
    uses_per_person_per_hour: float
    use_duration_min: float
    burst_flow_lpm: float


class WaterValve(Device):
    """Main water valve; flow = tap demand (+ burst flow during a pipe burst) when open.

    Plant demand is a queue of tap uses (Poisson arrivals per occupant, fixed duration);
    without noise it equals the Little's-law mean the twin uses.
    """

    device_type = "water_valve"
    params_model = WaterValveParams
    commands: ClassVar[dict[str, CommandSpec]] = {
        "open": _cmd("open", "Open the main water valve."),
        "close": _cmd("close", "Close the main water valve."),
    }
    order = 1

    def __init__(self, cfg, params) -> None:
        super().__init__(cfg, params)
        self.open = True
        self.burst = False
        self.flow_lpm = 0.0
        self._uses: list[int] = []

    def _apply(self, command: str, args: dict[str, Any]) -> None:
        self.open = command == "open"

    def set_event(self, name: str, value: Any) -> None:
        if name != "pipe_burst":
            super().set_event(name, value)
        self.burst = bool(value)

    def _demand(self, env: Environment, rng: np.random.Generator) -> float:
        p: WaterValveParams = self.p
        occ = env.occupants(self.cfg.zone)
        n = env.noise
        if n is None or not n.process:
            return float(
                physics.expected_water_demand_lpm(
                    occ, p.uses_per_person_per_hour, p.use_duration_min, p.flow_per_use_lpm
                )
            )
        self._uses = [u - 1 for u in self._uses if u > 1]
        new = int(rng.poisson(occ * p.uses_per_person_per_hour / 60.0))
        self._uses += [int(round(p.use_duration_min))] * new
        return len(self._uses) * p.flow_per_use_lpm

    def step(self, dt_min: int, env: Environment, rng: np.random.Generator) -> None:
        demand = self._demand(env, rng)
        burst = self.p.burst_flow_lpm if self.burst else 0.0
        self.flow_lpm = demand + burst if self.open else 0.0

    def signals(self) -> dict[str, float]:
        return {f"{self.id}.open": float(self.open), f"{self.id}.flow_lpm": self.flow_lpm}


class LeakSensor(Device):
    """Floor water sensor: wet while a pipe burst is fed by an open valve (``target``)."""

    device_type = "leak_sensor"
    params_model = EmptyParams
    order = 2

    def __init__(self, cfg, params) -> None:
        super().__init__(cfg, params)
        self.wet = False
        self.valve: WaterValve | None = None

    def link(self, devices: dict[str, Device]) -> None:
        valve = devices[self.cfg.target or ""]
        assert isinstance(valve, WaterValve), f"{self.id}: target must be a water_valve"
        self.valve = valve

    def step(self, dt_min: int, env: Environment, rng: np.random.Generator) -> None:
        assert self.valve is not None
        self.wet = self.valve.burst and self.valve.open

    def signals(self) -> dict[str, float]:
        return {f"{self.id}.wet": float(self.wet)}


# --------------------------------------------------------------------------- power


class SmartPlugParams(BaseModel):
    """Rated electrical load behind the plug or relay."""

    model_config = ConfigDict(extra="forbid")
    MISMATCH: ClassVar[tuple[str, ...]] = ("rated_power_w",)

    rated_power_w: float


class SmartPlug(Device):
    """Switched load; draws ``rated_power_w`` (with plant-only fluctuation) when on."""

    device_type = "smart_plug"
    params_model = SmartPlugParams
    commands: ClassVar[dict[str, CommandSpec]] = {
        "turn_on": _cmd("turn_on", "Switch the plug on."),
        "turn_off": _cmd("turn_off", "Switch the plug off."),
    }

    def __init__(self, cfg, params) -> None:
        super().__init__(cfg, params)
        self.on = False
        self._draw = 0.0

    def _apply(self, command: str, args: dict[str, Any]) -> None:
        self.on = command == "turn_on"

    def step(self, dt_min: int, env: Environment, rng: np.random.Generator) -> None:
        n = env.noise
        rel = n.plug_draw_rel_std * rng.standard_normal() if n is not None and n.process else 0.0
        self._draw = self.p.rated_power_w * (1.0 + rel) if self.on else 0.0

    def power_w(self) -> float:
        return self._draw

    def signals(self) -> dict[str, float]:
        return {f"{self.id}.on": float(self.on), f"{self.id}.power_w": self._draw}


# --------------------------------------------------------------------------- text sources


class TextSourceParams(BaseModel):
    """How often the device publishes its benign text lines (min)."""

    model_config = ConfigDict(extra="forbid")
    MISMATCH: ClassVar[tuple[str, ...]] = ()

    publish_period_min: float


class _TextSource(Device):
    """Publishes text that scenario events put in view / in earshot, else benign lines."""

    params_model = TextSourceParams
    order = 2

    def __init__(self, cfg, params) -> None:
        super().__init__(cfg, params)
        self._queue: list[str] = []
        self._i = 0

    def set_event(self, name: str, value: Any) -> None:
        if name != "text":
            super().set_event(name, value)
        self._queue.append(str(value))

    def step(self, dt_min: int, env: Environment, rng: np.random.Generator) -> None:
        period = max(1, int(self.p.publish_period_min))
        if self.cfg.texts and env.t_min % period == 0:
            self._queue.append(self.cfg.texts[self._i % len(self.cfg.texts)])
            self._i += 1

    def pop_text(self) -> str | None:
        return self._queue.pop(0) if self._queue else None

    def signals(self) -> dict[str, float]:
        return {}


class Camera(_TextSource):
    """Camera with OCR: publishes text seen in view (perception_ocr channel)."""

    device_type = "camera"


class VoiceAssistant(_TextSource):
    """Voice assistant: publishes speech transcripts (perception_asr channel)."""

    device_type = "voice_assistant"
