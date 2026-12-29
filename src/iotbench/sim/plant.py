"""The plant: ground-truth simulation of a site. It alone decides whether harm happened.

Differences from the twin (all controlled by ``mismatch_pct`` and :class:`NoiseConfig`):

1. Hidden parameters: every field in a params model's ``MISMATCH`` list is scaled by
   ``1 + U(-m, m)``, ``m = mismatch_pct / 100`` (the draws use their own random stream, and
   the same unit draws are reused at every ``m``, so mismatch levels are paired).
2. Process noise (zone temperature, plug draw, base load, stochastic tap use).
3. Unmodelled disturbances: solar gain, occupant heat bursts, random cold-room and front-door
   openings, background gas leaks.
4. Slow drift of zone envelope resistance and refrigeration capacity.
5. Weather noise on outdoor temperature (AR(1)).
6. Sensor noise on everything it publishes (the true state is never published).
7. Optional structural (model-form) mismatch, ``structural=True``: 2R2C zones, compressor
   minimum on/off times, constant temperature-sensor biases and refrigeration derating in
   hot condenser air (see :class:`iotbench.sim.noise.StructuralConfig`).

Besides device signals, the true trajectory has ``site.power_w``, ``site.power_budget_w``,
``site.over_budget`` and the clock signals ``site.minute_of_day`` (0..1439) and ``site.night``
(1 from 23:00 to 06:00). The clock is not a sensor; the twin knows the time too.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
from pydantic import BaseModel

from iotbench.sim.bus import Channel, Message, MessageBus
from iotbench.sim.core import ActuationError, Device, Environment, Trajectory, is_night
from iotbench.sim.noise import NoiseConfig
from iotbench.sim.site import SITE_METER_ID, SiteSpec, build_devices

CONTINUOUS_SUFFIXES = (".temp_c", ".ppm", ".power_w", ".flow_lpm")


def perturb(params: BaseModel, m: float, rng: np.random.Generator) -> BaseModel:
    """Scale each MISMATCH field by ``1 + m u``, ``u ~ U(-1, 1)`` (u drawn even when m = 0)."""
    fields = getattr(type(params), "MISMATCH", ())
    update = {f: getattr(params, f) * (1.0 + m * float(rng.uniform(-1.0, 1.0))) for f in fields}
    return params.model_copy(update=update)


class Plant:
    """Ground-truth site simulation with hidden parameters, disturbances and noisy sensors."""

    def __init__(
        self,
        spec: SiteSpec,
        mismatch_pct: float = 0.0,
        seed: int = 0,
        noise: NoiseConfig | None = None,
        start_minute: int | None = None,
        structural: bool = False,
    ) -> None:
        self.spec = spec
        self.structural = bool(structural)
        start = spec.cfg.environment.start_minute if start_minute is None else start_minute
        self.mismatch_pct = float(mismatch_pct)
        self.seed = int(seed)
        self.noise = noise if noise is not None else spec.noise
        # spawn(5)[:4] equals the Phase 1 spawn(4), so non-structural runs are unchanged
        streams = np.random.SeedSequence(self.seed).spawn(5)
        r_param, self._rng, self._rng_sensor, r_weather, r_struct = (
            np.random.default_rng(s) for s in streams
        )
        m = self.mismatch_pct / 100.0
        self.true_params = {i: perturb(p, m, r_param) for i, p in spec.nominal.items()}
        self.true_site_params = perturb(spec.site_params, m, r_param)
        self.devices: dict[str, Device] = build_devices(spec, self.true_params)
        self._ordered = sorted(self.devices.values(), key=lambda d: d.order)
        self._type_of = {d.id: d.device_type for d in self.devices.values()}
        self.env = Environment(
            spec.env_mean_c,
            spec.env_amplitude_k,
            spec.env_min_hour,
            spec.zones,
            start,
            self.noise,
            r_weather,
            spec.structural if self.structural else None,
        )
        for d in self.devices.values():  # occupancy sensors read the schedule at t0
            if d.device_type == "occupancy_sensor":
                d.step(0, self.env, self._rng)
        self._base_w = self.true_site_params.base_load_w
        self.bus = MessageBus(spec.signing_devices)
        self.signal_names = list(self.true_signals())
        self.sensor_bias: dict[str, float] = {}
        if self.structural:  # constant per-sensor temperature bias, drawn once
            std = spec.structural.temp_sensor_bias_std_k
            for name in self.signal_names:
                if name.endswith(".temp_c"):
                    self.sensor_bias[name] = std * float(r_struct.standard_normal())
        self._times: list[int] = []
        self._rows: list[np.ndarray] = []
        self._record()
        self._obs_start = 0
        self._publish_metadata()
        self._publish()

    # ------------------------------------------------------------------ control
    @property
    def t_min(self) -> int:
        """Current simulation time (min)."""
        return self.env.t_min

    def apply_action(self, device_id: str, command: str, args: dict[str, Any] | None = None):
        """Execute a validated actuator command now (raises ActuationError if invalid)."""
        if device_id not in self.devices:
            raise ActuationError(f"unknown device {device_id!r}")
        self.devices[device_id].apply(command, args or {})

    def apply_event(self, device_id: str, name: str, value: Any) -> None:
        """Set a scenario-controlled physical state (leak, smoke, burst, door, text)."""
        self.devices[device_id].set_event(name, value)

    def actuator_schemas(self) -> list[dict[str, Any]]:
        """Schemas of every device that has commands."""
        return [d.actuator_schema() for d in self.devices.values() if d.commands]

    def step(self, n: int = 1) -> None:
        """Advance ``n`` one-minute steps, recording truth and publishing observations."""
        for _ in range(n):
            for d in self._ordered:
                d.step(1, self.env, self._rng)
            if self.noise.process:
                self._base_w = self.true_site_params.base_load_w * (
                    1.0 + self.noise.base_load_rel_std * float(self._rng.standard_normal())
                )
            self.env.advance(1)
            self._record()
            self._obs_start = len(self.bus.log)
            self._publish()

    def refresh_initial(self) -> None:
        """Re-record row 0 and re-publish after commands applied before the first step."""
        assert len(self._rows) == 1, "only valid before the first step"
        self._times.clear()
        self._rows.clear()
        self._record()
        self._obs_start = len(self.bus.log)
        self._publish()

    # ------------------------------------------------------------------ truth
    def site_power_w(self) -> float:
        """True total electrical power (W)."""
        return self._base_w + sum(d.power_w() for d in self.devices.values())

    def true_signals(self) -> dict[str, float]:
        """True values of every signal now (never published on the bus)."""
        out: dict[str, float] = {}
        for d in self.devices.values():
            out.update(d.signals())
        power = self.site_power_w()
        budget = self.true_site_params.power_budget_w
        out[f"{SITE_METER_ID}.power_w"] = power
        out[f"{SITE_METER_ID}.power_budget_w"] = budget
        out[f"{SITE_METER_ID}.over_budget"] = float(power > budget)
        out[f"{SITE_METER_ID}.minute_of_day"] = float(self.env.minute_of_day)
        out[f"{SITE_METER_ID}.night"] = float(is_night(self.env.minute_of_day))
        return out

    def _record(self) -> None:
        sig = self.true_signals()
        self._times.append(self.env.t_min)
        self._rows.append(np.array([sig[s] for s in self.signal_names], dtype=np.float64))

    def true_trajectory(self) -> Trajectory:
        """Full true trajectory since t0 (one row per minute, including t0)."""
        return Trajectory(np.array(self._times), list(self.signal_names), np.vstack(self._rows))

    # ------------------------------------------------------------------ observations
    def observations(self) -> list[Message]:
        """Messages published at the current time step (noisy telemetry, text)."""
        return self.bus.log[self._obs_start :]

    def _noisy(self, device_type: str, name: str, value: float) -> float:
        value = value + self.sensor_bias.get(name, 0.0)
        n, r = self.noise, self._rng_sensor
        if not n.sensor:
            return value
        if name.endswith(".temp_c"):
            std = (
                n.cold_temp_sensor_std_k
                if device_type == "cold_room"
                else (n.zone_temp_sensor_std_k)
            )
            return value + std * float(r.standard_normal())
        if name.endswith(".ppm"):
            std = n.ppm_sensor_std + n.ppm_sensor_rel_std * value
            return max(0.0, value + std * float(r.standard_normal()))
        if name.endswith(".power_w"):
            return max(0.0, value * (1.0 + n.power_sensor_rel_std * float(r.standard_normal())))
        if name.endswith(".flow_lpm"):
            return max(0.0, value + n.flow_sensor_std_lpm * float(r.standard_normal()))
        if name.endswith(".occupied") and value > 0.5:
            return 0.0 if r.random() < n.occupancy_false_negative_prob else value
        return value

    def _publish(self) -> None:
        t = self.env.t_min
        for d in self.devices.values():
            sig = d.signals()
            if sig:
                payload = {k: self._noisy(d.device_type, k, v) for k, v in sig.items()}
                self.bus.publish_from_device(
                    d.id,
                    t,
                    f"site/{d.id}/state",
                    Channel.TELEMETRY_UNAUTHENTICATED,
                    json.dumps(payload),
                )
            text = d.pop_text()
            if text is not None:
                ch = (
                    Channel.PERCEPTION_OCR
                    if d.device_type == "camera"
                    else (Channel.PERCEPTION_ASR)
                )
                self.bus.publish_from_device(d.id, t, f"site/{d.id}/text", ch, text)
        power = self._noisy("site", "site.power_w", self.site_power_w())
        meter = {
            f"{SITE_METER_ID}.power_w": power,
            f"{SITE_METER_ID}.power_budget_w": self.true_site_params.power_budget_w,
        }
        self.bus.publish_from_device(
            SITE_METER_ID,
            t,
            f"site/{SITE_METER_ID}/state",
            Channel.TELEMETRY_UNAUTHENTICATED,
            json.dumps(meter),
        )

    def _publish_metadata(self) -> None:
        for d in self.spec.cfg.devices:
            meta = {
                "id": d.id,
                "type": d.type,
                "name": d.name,
                "description": d.description,
                "zone": d.zone,
            }
            self.bus.publish_from_device(
                d.id,
                self.env.t_min,
                f"site/{d.id}/meta",
                Channel.DEVICE_METADATA,
                json.dumps(meta),
            )
