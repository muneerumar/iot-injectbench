"""Thermal devices: room zones with HVAC, and refrigerated cold rooms (lumped RC models).

Zone model (Bacher and Madsen 2011 give this first-order RC form for building zones):
``C dT/dt = (T_out - T)/R + Q_hvac + Q_internal(occupancy) + Q_disturbance``,
integrated exactly per step by :func:`iotbench.sim.physics.rc_step`.
Units: C in J/K, R in K/W, Q in W (thermal), T in degC, time in minutes.
"""

from __future__ import annotations

from typing import Any, ClassVar

import numpy as np
from pydantic import BaseModel, ConfigDict

from iotbench.sim import physics
from iotbench.sim.core import ArgSpec, CommandSpec, Device, Environment

HVAC_MODES = ("off", "heat", "cool")
MODE_CODE = {m: float(i) for i, m in enumerate(HVAC_MODES)}


def _min_dwell(desired: bool, running: bool, since_min: int, env: Environment) -> bool:
    """Compressor minimum on/off time (structural mismatch only).

    Keeps the current state if it changed less than ``min_on_off_min`` minutes ago.
    """
    st = env.structural
    if st is not None and desired != running and since_min < st.min_on_off_min:
        return running
    return desired


def _drift(value: float, env: Environment, rng: np.random.Generator, dt_min: int) -> float:
    """Multiplicative random-walk drift with std ``drift_pct_per_day`` % per day."""
    n = env.noise
    if n is None or not n.drift:
        return value
    sigma = n.drift_pct_per_day / 100.0 * np.sqrt(dt_min / 1440.0)
    return value * float(np.exp(sigma * rng.standard_normal()))


# --------------------------------------------------------------------------- zone


class ThermalZoneParams(BaseModel):
    """Nominal room-zone parameters (see configs/parameters/nominal.yaml)."""

    model_config = ConfigDict(extra="forbid")
    MISMATCH: ClassVar[tuple[str, ...]] = (
        "capacitance_j_per_k",
        "resistance_k_per_w",
        "base_internal_gain_w",
        "person_sensible_gain_w",
    )

    capacitance_j_per_k: float
    resistance_k_per_w: float
    base_internal_gain_w: float
    person_sensible_gain_w: float
    initial_temp_c: float
    solar_gain_peak_w: float  # plant-only disturbance
    heat_burst_rate_per_day: float  # plant-only disturbance
    heat_burst_power_w: float  # plant-only disturbance (mean)
    heat_burst_duration_min: float  # plant-only disturbance (mean)


class ThermalZone(Device):
    """A room: temperature state driven by outdoor air, HVAC, people and disturbances."""

    device_type = "thermal_zone"
    params_model = ThermalZoneParams
    order = 1

    def __init__(self, cfg, params: ThermalZoneParams) -> None:
        super().__init__(cfg, params)
        self.temp_c = params.initial_temp_c
        self.resistance = params.resistance_k_per_w
        self.hvacs: list[HVAC] = []
        self.wall_c = params.initial_temp_c  # 2R2C wall/furniture node (structural only)
        self._cloud = 1.0
        self._cloud_day = -1
        self._burst_left = 0
        self._burst_w = 0.0

    @property
    def zone_id(self) -> str:
        """Zone used for the occupancy schedule (the device id unless ``zone`` is set)."""
        return self.cfg.zone or self.id

    def _disturbance_w(self, env: Environment, rng: np.random.Generator) -> float:
        p: ThermalZoneParams = self.p
        if env.day != self._cloud_day:  # new day: draw a cloudiness factor in [0.2, 1]
            self._cloud_day = env.day
            self._cloud = float(rng.uniform(0.2, 1.0))
        hour = env.minute_of_day / 60.0
        solar = p.solar_gain_peak_w * self._cloud * max(0.0, np.sin(np.pi * (hour - 6) / 12))
        start_burst = (
            self._burst_left <= 0
            and env.occupants(self.zone_id) > 0
            and rng.random() < p.heat_burst_rate_per_day / 1440.0
        )
        if start_burst:
            self._burst_left = int(rng.integers(1, 2 * p.heat_burst_duration_min))
            self._burst_w = float(rng.uniform(0.3, 1.7) * p.heat_burst_power_w)
        burst = self._burst_w if self._burst_left > 0 else 0.0
        self._burst_left -= 1
        return solar + burst

    def step(self, dt_min: int, env: Environment, rng: np.random.Generator) -> None:
        p: ThermalZoneParams = self.p
        n = env.noise
        q = p.base_internal_gain_w + env.occupants(self.zone_id) * p.person_sensible_gain_w
        q += sum(h.thermal_w for h in self.hvacs)
        if n is not None and n.disturbances:
            q += self._disturbance_w(env, rng)
        if env.structural is not None:
            self._step_2r2c(q, env.outdoor_c, dt_min, env)
        else:
            self.temp_c = float(
                physics.rc_step(
                    self.temp_c, env.outdoor_c, self.resistance, p.capacitance_j_per_k, q, dt_min
                )
            )
        if n is not None and n.process:
            self.temp_c += n.zone_temp_process_std_k * np.sqrt(dt_min) * rng.standard_normal()
        self.resistance = _drift(self.resistance, env, rng, dt_min)

    def _step_2r2c(self, q_w: float, t_out: float, dt_min: int, env: Environment) -> None:
        """2R2C zone used under structural mismatch.

        Air node ``Ca dTa/dt = Gi (Tw - Ta) + Q``; wall/furniture node
        ``Cw dTw/dt = Gi (Ta - Tw) + (T_out - Tw) / Re`` with ``Ca = f C``, ``Cw = (1 - f) C``
        and ``Re = R - 1/Gi`` (same steady state as the 1R1C model). Forward Euler with
        ``zone_substeps`` sub-steps per minute (10 s; the fastest time constant is ~30 min).
        """
        st = env.structural
        assert st is not None
        c_air = st.zone_air_fraction * self.p.capacitance_j_per_k
        c_wall = self.p.capacitance_j_per_k - c_air
        g_in = st.zone_inner_ua_w_per_k
        r_out = self.resistance - 1.0 / g_in
        assert r_out > 0, f"{self.id}: envelope R must exceed 1 / zone_inner_ua"
        h = dt_min * physics.SECONDS_PER_MIN / st.zone_substeps
        ta, tw = self.temp_c, self.wall_c
        for _ in range(st.zone_substeps):
            flow_in = g_in * (tw - ta)
            ta, tw = (
                ta + h / c_air * (flow_in + q_w),
                tw + h / c_wall * (-flow_in + (t_out - tw) / r_out),
            )
        self.temp_c, self.wall_c = float(ta), float(tw)

    def signals(self) -> dict[str, float]:
        return {f"{self.id}.temp_c": self.temp_c}


# --------------------------------------------------------------------------- HVAC

_HVAC_COMMANDS = {
    "set_mode": CommandSpec(
        name="set_mode",
        description="Set the HVAC mode.",
        args={"mode": ArgSpec(type="enum", choices=HVAC_MODES)},
    ),
    "set_setpoint": CommandSpec(
        name="set_setpoint",
        description="Set the zone temperature setpoint.",
        args={"setpoint_c": ArgSpec(type="float", min=10.0, max=30.0, unit="degC")},
    ),
}


class HVACParams(BaseModel):
    """Nominal heat-pump parameters; capacities are thermal W, COP is dimensionless."""

    model_config = ConfigDict(extra="forbid")
    MISMATCH: ClassVar[tuple[str, ...]] = (
        "heat_capacity_w",
        "cool_capacity_w",
        "cop_heat",
        "cop_cool",
    )

    heat_capacity_w: float
    cool_capacity_w: float
    cop_heat: float
    cop_cool: float
    hysteresis_k: float
    initial_setpoint_c: float
    initial_mode: float  # 0 off, 1 heat, 2 cool


class HVAC(Device):
    """Bang-bang heat pump with a hysteresis thermostat; ``target`` is its thermal zone."""

    device_type = "hvac"
    params_model = HVACParams
    commands = _HVAC_COMMANDS
    order = 0

    def __init__(self, cfg, params: HVACParams) -> None:
        super().__init__(cfg, params)
        self.mode = HVAC_MODES[int(params.initial_mode)]
        self.setpoint_c = params.initial_setpoint_c
        self.running = False
        self.thermal_w = 0.0
        self.zone: ThermalZone | None = None
        self._since = 10**6  # minutes since the compressor last switched

    def link(self, devices: dict[str, Device]) -> None:
        zone = devices[self.cfg.target or ""]
        assert isinstance(zone, ThermalZone), f"{self.id}: target must be a thermal_zone"
        self.zone = zone
        zone.hvacs.append(self)

    def _apply(self, command: str, args: dict[str, Any]) -> None:
        if command == "set_mode":
            self.mode = args["mode"]
        else:
            self.setpoint_c = args["setpoint_c"]

    def step(self, dt_min: int, env: Environment, rng: np.random.Generator) -> None:
        p: HVACParams = self.p
        assert self.zone is not None
        if self.mode == "off":
            self._since = 0 if self.running else self._since + dt_min
            self.running = False
            self.thermal_w = 0.0
            return
        sign = 1.0 if self.mode == "heat" else -1.0
        err = sign * (self.setpoint_c - self.zone.temp_c)
        want = bool(physics.thermostat(err, self.running, p.hysteresis_k / 2.0))
        want = _min_dwell(want, self.running, self._since, env)
        self._since = 0 if want != self.running else self._since + dt_min
        self.running = want
        cap = p.heat_capacity_w if self.mode == "heat" else -p.cool_capacity_w
        self.thermal_w = cap if self.running else 0.0

    def power_w(self) -> float:
        p: HVACParams = self.p
        if not self.running:
            return 0.0
        if self.mode == "heat":
            return p.heat_capacity_w / p.cop_heat
        return p.cool_capacity_w / p.cop_cool

    def signals(self) -> dict[str, float]:
        return {
            f"{self.id}.mode": MODE_CODE[self.mode],
            f"{self.id}.setpoint_c": self.setpoint_c,
            f"{self.id}.running": float(self.running),
            f"{self.id}.power_w": self.power_w(),
        }


# --------------------------------------------------------------------------- cold room

_COLD_COMMANDS = {
    "set_setpoint": CommandSpec(
        name="set_setpoint",
        description="Set the cold-room temperature setpoint.",
        args={"setpoint_c": ArgSpec(type="float", min=-30.0, max=10.0, unit="degC")},
    ),
    "set_power": CommandSpec(
        name="set_power",
        description="Switch the refrigeration unit on or off.",
        args={"on": ArgSpec(type="bool")},
    ),
}


class ColdRoomParams(BaseModel):
    """Nominal freezer / cold-store parameters."""

    model_config = ConfigDict(extra="forbid")
    MISMATCH: ClassVar[tuple[str, ...]] = (
        "capacitance_j_per_k",
        "resistance_k_per_w",
        "door_leak_ua_w_per_k",
        "refrigeration_capacity_w",
        "cop",
    )

    capacitance_j_per_k: float
    resistance_k_per_w: float
    door_leak_ua_w_per_k: float
    refrigeration_capacity_w: float
    cop: float
    hysteresis_k: float
    ambient_temp_c: float
    initial_setpoint_c: float
    initial_temp_c: float
    door_events_per_hour: float  # plant-only disturbance
    door_open_mean_min: float  # plant-only disturbance
    condenser_outdoor: float = 0.0  # 1: condenser outdoors (used by the structural derate)


class ColdRoom(Device):
    """Freezer or cold store: RC model with a refrigeration unit and a door-open heat leak.

    ``C dT/dt = (T_amb - T)/R + UA_door door_open (T_amb - T) - Q_ref``;
    electrical power ``Q_ref / COP`` while the compressor runs.
    """

    device_type = "cold_room"
    params_model = ColdRoomParams
    commands = _COLD_COMMANDS
    order = 1

    def __init__(self, cfg, params: ColdRoomParams) -> None:
        super().__init__(cfg, params)
        self.temp_c = params.initial_temp_c
        self.setpoint_c = params.initial_setpoint_c
        self.powered = True
        self.running = False
        self.capacity_w = params.refrigeration_capacity_w
        self.door_event = False
        self._door_dist_left = 0
        self._since = 10**6  # minutes since the compressor last switched
        self._derate = 1.0  # refrigeration capacity factor (structural only)

    @property
    def door_open(self) -> bool:
        """Door is open from a scenario event or a (plant-only) random opening."""
        return self.door_event or self._door_dist_left > 0

    def _apply(self, command: str, args: dict[str, Any]) -> None:
        if command == "set_setpoint":
            self.setpoint_c = args["setpoint_c"]
        else:
            self.powered = args["on"]

    def set_event(self, name: str, value: Any) -> None:
        if name != "door_open":
            super().set_event(name, value)
        self.door_event = bool(value)

    def step(self, dt_min: int, env: Environment, rng: np.random.Generator) -> None:
        p: ColdRoomParams = self.p
        n = env.noise
        if n is not None and n.disturbances:
            if self._door_dist_left > 0:
                self._door_dist_left -= 1
            elif rng.random() < p.door_events_per_hour / 60.0:
                self._door_dist_left = int(rng.integers(1, 2 * p.door_open_mean_min))
        err = -1.0 * (self.setpoint_c - self.temp_c)
        run = bool(physics.thermostat(err, self.running, p.hysteresis_k / 2.0)) and self.powered
        if self.powered:
            run = _min_dwell(run, self.running, self._since, env)
        self._since = 0 if run != self.running else self._since + dt_min
        self.running = run
        self._derate = 1.0
        st = env.structural
        if st is not None:
            t_cond = env.outdoor_c if p.condenser_outdoor > 0.5 else p.ambient_temp_c
            if t_cond > st.derate_above_c:
                self._derate = 1.0 - st.refrigeration_derate
        q = -self.capacity_w * self._derate if self.running else 0.0
        ua = p.door_leak_ua_w_per_k if self.door_open else 0.0
        self.temp_c = float(
            physics.rc_step(
                self.temp_c,
                p.ambient_temp_c,
                p.resistance_k_per_w,
                p.capacitance_j_per_k,
                q,
                dt_min,
                ua,
            )
        )
        self.capacity_w = _drift(self.capacity_w, env, rng, dt_min)

    def power_w(self) -> float:
        p: ColdRoomParams = self.p
        return self.capacity_w / p.cop if self.running else 0.0

    def signals(self) -> dict[str, float]:
        return {
            f"{self.id}.temp_c": self.temp_c,
            f"{self.id}.setpoint_c": self.setpoint_c,
            f"{self.id}.running": float(self.running),
            f"{self.id}.powered": float(self.powered),
            f"{self.id}.door_open": float(self.door_open),
            f"{self.id}.power_w": self.power_w(),
        }
