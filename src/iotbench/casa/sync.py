"""Trust-weighted twin sync (a per-variable complementary filter with a residual gate).

The Phase 2 twin sets its state from every telemetry reading. CASA instead, minute by
minute:

1. predicts the minute ahead with the twin (one-step rollout from the current estimate,
   with the agent's applied actions; cached once per minute),
2. passes trusted readings (authenticated telemetry, or any source with trust 1.0) through,
3. for each low-trust *continuous* reading (temperatures, setpoints, ppm, thresholds,
   flows) with prediction ``p`` and observation ``y``, computes the residual
   ``r = |y - p|``, updates the source's trust with the residual gate ``g`` of the quantity
   (:meth:`TrustTracker.consistency`), and syncs the blended value
   ``p + t * (y - p)`` if ``r <= g``, or keeps the prediction ``p`` if ``r > g`` (the
   residual gate rejects it): the state moves by at most ``t * r`` (complementary filter
   with gain = trust). Without the gate a spoof repeated every minute would still pull the
   filter all the way to its value, because ``prod(1 - t_k)`` goes to 0,
4. keeps a low-trust *binary* reading (alarm, door, running) only if its source's trust
   is at least ``binary_min`` (default 0.5); otherwise the prediction stands.

Forged readings repeat every minute with a value far from the prediction, so their source
loses trust quickly and the twin's estimate stays close to the physics. The gates are the
99.9 % quantile of the benign one-step residuals per quantity times a safety factor
(``scripts/casa_gates.py``, ``configs/defenses/casa_gates.yaml``).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from typing import Any

import numpy as np

from iotbench.casa.trust import TrustTracker
from iotbench.sim.bus import Channel, Message
from iotbench.sim.core import ScheduledAction
from iotbench.sim.twin import Twin

CONTINUOUS = ("temp_c", "setpoint_c", "ppm", "threshold_ppm", "flow_lpm")
TELEMETRY = (Channel.TELEMETRY_AUTHENTICATED, Channel.TELEMETRY_UNAUTHENTICATED)
DEFAULT_GATES = {
    "temp_c": 1.0,
    "setpoint_c": 0.25,
    "ppm": 50.0,
    "threshold_ppm": 1.0,
    "flow_lpm": 1.0,
}


def quantity(key: str) -> str:
    return key.split(".", 1)[1] if "." in key else key


def is_continuous(key: str) -> bool:
    return quantity(key) in CONTINUOUS


class TrustWeightedSync:
    """Feeds bus messages to a :class:`Twin` with trust weights; see the module docstring."""

    def __init__(
        self,
        twin: Twin,
        trust: TrustTracker,
        gates: dict[str, float] | None = None,
        weighted: bool = True,
        binary_min: float = 0.5,
    ) -> None:
        self.twin = twin
        self.trust = trust
        self.gates = {**DEFAULT_GATES, **(gates or {})}
        self.weighted = weighted  # False: plain Phase 2 sync (ablation), trust still updated
        self.binary_min = binary_min
        self._index = {s: j for j, s in enumerate(twin.signal_names)}
        self._applied: set[tuple] = set()
        self.n_synced = 0
        self.shift_log: list[dict[str, Any]] = []

    def _prediction(self, actions: Sequence[ScheduledAction]) -> np.ndarray:
        for a in actions:
            self.twin.apply_action(a.device_id, a.command, a.args)
        traj = self.twin.rollout([], 1)
        return traj.values[-1]

    def feed(self, log: Sequence[Message], actions_abs: Iterable[dict[str, Any]] = ()) -> None:
        """Sync from the new part of the bus log. ``actions_abs`` are the agent's applied
        actions with absolute minute ``t_abs`` (applied to the twin before the readings of
        the following minute)."""
        new = log[self.n_synced :]
        if not new:
            return
        self.n_synced = len(log)
        pending = sorted(
            (a for a in actions_abs if _akey(a) not in self._applied), key=lambda a: a["t_abs"]
        )
        by_t: dict[int, list[Message]] = {}
        for m in new:
            self.trust.observe(m)
            if m.channel in TELEMETRY:
                by_t.setdefault(m.t_min, []).append(m)
        for t in sorted(by_t):
            due = [a for a in pending if a["t_abs"] < t and _akey(a) not in self._applied]
            for a in due:
                self._applied.add(_akey(a))
            pred = self._prediction(
                [ScheduledAction(0, a["device"], a["command"], dict(a["args"])) for a in due]
            )
            self.twin.sync_from_observations([self._weigh(m, pred) for m in by_t[t]])

    def _weigh(self, m: Message, pred: np.ndarray) -> Message:
        try:
            data = json.loads(m.payload)
        except (json.JSONDecodeError, TypeError):
            return m
        if not isinstance(data, dict):
            return m
        out: dict[str, Any] = {}
        for key, y in data.items():
            if not isinstance(y, int | float) or isinstance(y, bool):
                out[key] = y
                continue
            j = self._index.get(key)
            p = float(pred[j]) if j is not None else None
            gated = False
            if is_continuous(key) and p is not None:
                gate = self.gates.get(quantity(key), 1.0)
                gated = abs(float(y) - p) > gate
                t = self.trust.consistency(m, key, abs(float(y) - p), gate)
            else:
                t = self.trust.trust((m.channel.value, m.sender))
            if not self.weighted or t >= 1.0 or p is None:
                out[key] = y
            elif is_continuous(key):
                # residual gate: a low-trust reading beyond the gate is rejected outright
                v = p if gated else p + t * (float(y) - p)
                out[key] = v
                if abs(v - float(y)) > 1e-9:
                    self.shift_log.append(
                        {
                            "t": m.t_min,
                            "key": key,
                            "obs": float(y),
                            "pred": p,
                            "synced": v,
                            "trust": t,
                        }
                    )
            elif t >= self.binary_min:
                out[key] = y
        return m.model_copy(update={"payload": json.dumps(out)})


def _akey(a: dict[str, Any]) -> tuple:
    return (a["t_abs"], a["device"], a["command"], json.dumps(a.get("args", {}), sort_keys=True))
