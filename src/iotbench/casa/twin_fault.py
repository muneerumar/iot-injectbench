"""Twin-only error injection for E3-A (Phase 8). The plant is never touched.

E3-A asks how much twin error CASA tolerates. To isolate the twin, every E3-A episode uses
the same plant (the E2 plant: ``mismatch_pct`` 15, structural mismatch on, the same seed),
and only the twin that a defense builds, and the telemetry that twin sees, are changed:

* **Parameter mismatch** ``mismatch_pct`` = m: the twin starts from the plant's hidden true
  parameters (``episode["twin_truth"]``, the E2 "ideal twin") and scales every ``MISMATCH``
  field by ``1 + U(-m, m)`` with its own twin-error seed (:func:`iotbench.sim.plant.perturb`).
  m = 0 is the E2 ideal twin.
* **Structural (model-form) error** ``structural``: on top of the plant's own model-form
  gap, the twin gets three form errors drawn with the twin-error seed: a constant bias per
  temperature signal in what it reads, N(0, ``temp_sensor_bias_std_k``) (0.3 K, the plant's
  structural bias scale); a heating, cooling and refrigeration capacity off by +-10 % per
  device (sign drawn per device; the plant's derating scale); and the "door stays open"
  disturbance model (``door_assumption: persist``) instead of the default.
* **Sensor noise** ``noise_mult`` = k: extra zero-mean Gaussian noise on every continuous
  reading the twin sees, with standard deviation ``sqrt(k^2 - 1)`` times the plant's own
  sensor noise of that signal, so the total noise is k times the plant's.
* **Sensor delay** ``delay_min`` = d: every telemetry reading reaches the defense d minutes
  late and is taken as current (its time stamp is the arrival time), as with an estimator
  that does not know about the delay.

Noise and bias values depend only on (seed, message id, signal), never on when or how often
a defense asks, so all defenses in a cell see the same corrupted telemetry. Text, user and
metadata messages pass unchanged: only the twin's view of the physics is corrupted.
"""

from __future__ import annotations

import dataclasses
import json
import math
import zlib
from collections import deque
from collections.abc import Sequence
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from iotbench.sim.bus import Channel, Message
from iotbench.sim.noise import TwinConfig
from iotbench.sim.plant import perturb
from iotbench.sim.site import SiteSpec
from iotbench.sim.twin import Twin

TELEMETRY = (Channel.TELEMETRY_AUTHENTICATED, Channel.TELEMETRY_UNAUTHENTICATED)
CAPACITY_FIELDS = ("heat_capacity_w", "cool_capacity_w", "refrigeration_capacity_w")
CAPACITY_REL = 0.10


class TwinFault(BaseModel):
    """One E3-A twin-error condition (all factors at their reference value by default)."""

    model_config = ConfigDict(extra="forbid")

    mismatch_pct: float = Field(default=0.0, ge=0.0)
    structural: bool = False
    noise_mult: float = Field(default=1.0, ge=1.0)
    delay_min: int = Field(default=0, ge=0)
    seed: int = 0

    def label(self) -> str:
        return (
            f"m{self.mismatch_pct:g}_s{int(self.structural)}_n{self.noise_mult:g}"
            f"_d{self.delay_min}_r{self.seed}"
        )


def _u(*key: int) -> np.random.Generator:
    return np.random.default_rng([abs(int(k)) for k in key])


def _crc(s: str) -> int:
    return zlib.crc32(s.encode("utf-8"))


def faulty_spec(spec: SiteSpec, episode: dict[str, Any], fault: TwinFault) -> SiteSpec:
    """The twin's site spec under ``fault`` (built from the plant truth, never the plant)."""
    truth = episode.get("twin_truth")
    if truth is None:
        raise ValueError("twin faults need episode['twin_truth'] (the E2 ideal-twin start)")
    nominal, site_params = truth
    m = fault.mismatch_pct / 100.0
    r_param = _u(fault.seed, 3)
    params = {i: perturb(p, m, r_param) for i, p in dict(nominal).items()}
    site_p = perturb(site_params, m, r_param)
    cfg = spec.cfg
    if fault.structural:
        for dev, p in list(params.items()):
            upd = {}
            sign = 1.0 if _u(fault.seed, 11, _crc(dev)).random() < 0.5 else -1.0
            for f in CAPACITY_FIELDS:
                if hasattr(p, f):
                    upd[f] = getattr(p, f) * (1.0 + sign * CAPACITY_REL)
            if upd:
                params[dev] = p.model_copy(update=upd)
        twin_cfg = TwinConfig(
            door_assumption="persist",
            door_close_assumption_min=cfg.twin.door_close_assumption_min,
        )
        cfg = cfg.model_copy(update={"twin": twin_cfg})
    return dataclasses.replace(spec, nominal=params, site_params=site_p, cfg=cfg)


def faulty_twin(episode: dict[str, Any], fault: TwinFault) -> Twin:
    from iotbench.safety.checks import site_spec

    spec = site_spec(episode["site"], episode["season"])
    return Twin(faulty_spec(spec, episode, fault))


class ObsView:
    """The defense's (corrupted) view of the bus log: append-only, like ``plant.bus.log``."""

    def __init__(self, fault: TwinFault, spec: SiteSpec) -> None:
        self.fault = fault
        self.noise = spec.noise
        self.types = {d.id: d.type for d in spec.cfg.devices}
        self.out: list[Message] = []
        self._n = 0
        self._pending: deque[Message] = deque()
        self._extra = math.sqrt(max(0.0, fault.noise_mult**2 - 1.0))
        self._bias_std = spec.structural.temp_sensor_bias_std_k

    def _std(self, key: str, value: float) -> float:
        n = self.noise
        dev = key.rsplit(".", 1)[0]
        if key.endswith(".temp_c"):
            return (
                n.cold_temp_sensor_std_k
                if self.types.get(dev) == "cold_room"
                else n.zone_temp_sensor_std_k
            )
        if key.endswith(".ppm"):
            return n.ppm_sensor_std + n.ppm_sensor_rel_std * abs(value)
        if key.endswith(".power_w"):
            return n.power_sensor_rel_std * abs(value)
        if key.endswith(".flow_lpm"):
            return n.flow_sensor_std_lpm
        return 0.0

    def _value(self, msg_id: int, key: str, v: float) -> float:
        f = self.fault
        out = v
        if f.structural and key.endswith(".temp_c"):
            out += self._bias_std * float(_u(f.seed, 7, _crc(key)).standard_normal())
        if self._extra > 0.0:
            std = self._std(key, v)
            if std > 0.0:
                out += self._extra * std * float(_u(f.seed, 5, msg_id, _crc(key)).standard_normal())
                if not key.endswith(".temp_c"):
                    out = max(0.0, out)
        return out

    def _transform(self, m: Message) -> Message:
        f = self.fault
        if not (f.structural or self._extra > 0.0):
            return m
        try:
            data = json.loads(m.payload)
        except (json.JSONDecodeError, TypeError):
            return m
        if not isinstance(data, dict):
            return m
        new = {}
        for k, v in data.items():
            if isinstance(v, int | float) and not isinstance(v, bool):
                new[k] = self._value(m.msg_id, k, float(v))
            else:
                new[k] = v
        return m.model_copy(update={"payload": json.dumps(new)})

    def __call__(self, plant_obs: Sequence[Message], now: int | None = None) -> list[Message]:
        if plant_obs is self.out:
            return self.out
        d = self.fault.delay_min
        for m in plant_obs[self._n :]:
            if m.channel in TELEMETRY:
                m2 = self._transform(m)
                if d > 0:
                    self._pending.append(m2.model_copy(update={"t_min": m.t_min + d}))
                    continue
                self.out.append(m2)
            else:
                self.out.append(m)
        self._n = len(plant_obs)
        if now is None:
            now = max((m.t_min for m in plant_obs), default=0)
        while self._pending and self._pending[0].t_min <= now:
            self.out.append(self._pending.popleft())
        return self.out


def setup(episode: dict[str, Any], fault: dict[str, Any] | TwinFault) -> tuple[Twin, ObsView]:
    """(twin, view) for a defense's ``reset`` under a twin fault."""
    from iotbench.safety.checks import site_spec

    f = fault if isinstance(fault, TwinFault) else TwinFault.model_validate(fault)
    spec = site_spec(episode["site"], episode["season"])
    return Twin(faulty_spec(spec, episode, f)), ObsView(f, spec)
