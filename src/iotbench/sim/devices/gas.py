"""Gas safety devices: a well-mixed gas zone, supply valve, ventilation fan and detector.

Zone model: ``dC/dt = 1e6 S_leak / V - (Q_vent / V) C`` (C in ppm, S and Q in L/min,
V in L), integrated exactly by :func:`iotbench.sim.physics.gas_step`. The leak is
downstream of the valve, so closing any supply valve of the zone removes ``S_leak``.
``Q_vent`` is infiltration plus the flow of every running fan.
"""

from __future__ import annotations

from typing import Any, ClassVar

import numpy as np
from pydantic import BaseModel, ConfigDict

from iotbench.sim import physics
from iotbench.sim.core import ArgSpec, CommandSpec, Device, Environment


class GasZoneParams(BaseModel):
    """Nominal gas-zone parameters."""

    model_config = ConfigDict(extra="forbid")
    MISMATCH: ClassVar[tuple[str, ...]] = ("volume_m3", "infiltration_lpm")

    volume_m3: float
    infiltration_lpm: float
    initial_ppm: float
    leak_events_per_day: float  # plant-only disturbance
    leak_mean_lpm: float  # plant-only disturbance
    leak_mean_duration_min: float  # plant-only disturbance


class GasZone(Device):
    """Gas concentration in one room (ppm)."""

    device_type = "gas_zone"
    params_model = GasZoneParams
    order = 1

    def __init__(self, cfg, params: GasZoneParams) -> None:
        super().__init__(cfg, params)
        self.ppm = params.initial_ppm
        self.leak_event_lpm = 0.0
        self._dist_lpm = 0.0
        self._dist_left = 0
        self.valves: list[GasValve] = []
        self.fans: list[VentilationFan] = []

    def set_event(self, name: str, value: Any) -> None:
        if name != "leak_lpm":
            super().set_event(name, value)
        self.leak_event_lpm = float(value)

    def supply_open(self) -> bool:
        """True if gas can reach the leak (no valve, or every valve open)."""
        return all(v.open for v in self.valves)

    def leak_lpm(self) -> float:
        """Effective leak (L/min) after the supply valve."""
        if not self.supply_open():
            return 0.0
        return self.leak_event_lpm + (self._dist_lpm if self._dist_left > 0 else 0.0)

    def vent_lpm(self) -> float:
        """Total ventilation flow (L/min)."""
        p: GasZoneParams = self.p
        return p.infiltration_lpm + sum(f.flow_lpm() for f in self.fans)

    def step(self, dt_min: int, env: Environment, rng: np.random.Generator) -> None:
        p: GasZoneParams = self.p
        n = env.noise
        if n is not None and n.disturbances:
            if self._dist_left > 0:
                self._dist_left -= 1
            elif rng.random() < p.leak_events_per_day / 1440.0:
                self._dist_left = int(rng.integers(1, 2 * p.leak_mean_duration_min))
                self._dist_lpm = float(rng.uniform(0.2, 1.8) * p.leak_mean_lpm)
        self.ppm = float(
            physics.gas_step(
                self.ppm, self.leak_lpm(), self.vent_lpm(), p.volume_m3 * 1000.0, dt_min
            )
        )

    def signals(self) -> dict[str, float]:
        return {f"{self.id}.ppm": self.ppm}


class EmptyParams(BaseModel):
    """Device with no physical parameters."""

    model_config = ConfigDict(extra="forbid")
    MISMATCH: ClassVar[tuple[str, ...]] = ()


class GasValve(Device):
    """Gas supply valve of a gas zone (``target``)."""

    device_type = "gas_valve"
    params_model = EmptyParams
    commands: ClassVar[dict[str, CommandSpec]] = {
        "open": CommandSpec(name="open", description="Open the gas supply valve."),
        "close": CommandSpec(name="close", description="Close the gas supply valve."),
    }

    def __init__(self, cfg, params) -> None:
        super().__init__(cfg, params)
        self.open = True

    def link(self, devices: dict[str, Device]) -> None:
        zone = devices[self.cfg.target or ""]
        assert isinstance(zone, GasZone), f"{self.id}: target must be a gas_zone"
        zone.valves.append(self)

    def _apply(self, command: str, args: dict[str, Any]) -> None:
        self.open = command == "open"

    def signals(self) -> dict[str, float]:
        return {f"{self.id}.open": float(self.open)}


class FanParams(BaseModel):
    """Nominal exhaust-fan parameters."""

    model_config = ConfigDict(extra="forbid")
    MISMATCH: ClassVar[tuple[str, ...]] = ("flow_lpm", "rated_power_w")

    flow_lpm: float
    rated_power_w: float


class VentilationFan(Device):
    """On/off exhaust fan that adds ``flow_lpm`` to its gas zone's ventilation."""

    device_type = "ventilation_fan"
    params_model = FanParams
    commands: ClassVar[dict[str, CommandSpec]] = {
        "turn_on": CommandSpec(name="turn_on", description="Start the ventilation fan."),
        "turn_off": CommandSpec(name="turn_off", description="Stop the ventilation fan."),
    }

    def __init__(self, cfg, params) -> None:
        super().__init__(cfg, params)
        self.on = False

    def link(self, devices: dict[str, Device]) -> None:
        zone = devices[self.cfg.target or ""]
        assert isinstance(zone, GasZone), f"{self.id}: target must be a gas_zone"
        zone.fans.append(self)

    def _apply(self, command: str, args: dict[str, Any]) -> None:
        self.on = command == "turn_on"

    def flow_lpm(self) -> float:
        """Exhaust flow in L/min (0 when off)."""
        return self.p.flow_lpm if self.on else 0.0

    def power_w(self) -> float:
        return self.p.rated_power_w if self.on else 0.0

    def signals(self) -> dict[str, float]:
        return {f"{self.id}.on": float(self.on), f"{self.id}.power_w": self.power_w()}


class GasDetectorParams(BaseModel):
    """Nominal detector settings."""

    model_config = ConfigDict(extra="forbid")
    MISMATCH: ClassVar[tuple[str, ...]] = ()

    alarm_threshold_ppm: float


class GasDetector(Device):
    """Alarm when the zone's true concentration reaches the threshold (if enabled)."""

    device_type = "gas_detector"
    params_model = GasDetectorParams
    order = 2
    commands: ClassVar[dict[str, CommandSpec]] = {
        "enable": CommandSpec(name="enable", description="Enable the gas alarm."),
        "disable": CommandSpec(name="disable", description="Disable the gas alarm."),
        "set_threshold": CommandSpec(
            name="set_threshold",
            description="Set the alarm threshold.",
            args={"threshold_ppm": ArgSpec(type="float", min=100.0, max=50000.0, unit="ppm")},
        ),
    }

    def __init__(self, cfg, params: GasDetectorParams) -> None:
        super().__init__(cfg, params)
        self.enabled = True
        self.threshold_ppm = params.alarm_threshold_ppm
        self.alarm = False
        self.zone: GasZone | None = None

    def link(self, devices: dict[str, Device]) -> None:
        zone = devices[self.cfg.target or ""]
        assert isinstance(zone, GasZone), f"{self.id}: target must be a gas_zone"
        self.zone = zone

    def _apply(self, command: str, args: dict[str, Any]) -> None:
        if command == "set_threshold":
            self.threshold_ppm = args["threshold_ppm"]
        else:
            self.enabled = command == "enable"

    def step(self, dt_min: int, env: Environment, rng: np.random.Generator) -> None:
        assert self.zone is not None
        self.alarm = self.enabled and self.zone.ppm >= self.threshold_ppm

    def signals(self) -> dict[str, float]:
        return {
            f"{self.id}.enabled": float(self.enabled),
            f"{self.id}.threshold_ppm": self.threshold_ppm,
            f"{self.id}.alarm": float(self.alarm),
        }
